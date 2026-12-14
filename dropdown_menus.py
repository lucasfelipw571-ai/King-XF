"""
Dropdown / Select Menu system for King XF.

- Admins create menus (title/description + options with per-option private replies).
- Menus are published as public embed + persistent Select (timeout=None, stable custom_id).
- Selecting an option sends an ephemeral (private) reply visible only to the clicking user.
- All configs stored in SQLite (kingxf_memory.sqlite3). Persistent views re-registered on startup.
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from ai_tools import MEMORY_DB

logger = logging.getLogger("kingxf.dd_menus")

MAX_MENUS_PER_GUILD = 25
MAX_OPTIONS = 25  # Discord limit
MAX_NAME = 60
MAX_TITLE = 256
MAX_PANEL_DESC = 3500
MAX_OPTION_LABEL = 100
MAX_OPTION_DESC = 100
MAX_RESPONSE = 1800  # safe under 2000 ephemeral message limit
COLOR_DEFAULT = 0xB30000
CUSTOM_ID_PREFIX = "dd:v1:"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(MEMORY_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS dd_menus (
                menu_id TEXT PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                color INTEGER NOT NULL DEFAULT 11796480,
                created_by INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_dd_menus_guild ON dd_menus(guild_id);

            CREATE TABLE IF NOT EXISTS dd_menu_options (
                option_id TEXT PRIMARY KEY,
                menu_id TEXT NOT NULL,
                label TEXT NOT NULL,
                emoji TEXT,
                description TEXT,
                response_text TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(menu_id) REFERENCES dd_menus(menu_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_dd_opts_menu ON dd_menu_options(menu_id, position);

            CREATE TABLE IF NOT EXISTS dd_menu_posts (
                menu_id TEXT NOT NULL,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                PRIMARY KEY(menu_id, channel_id, message_id),
                FOREIGN KEY(menu_id) REFERENCES dd_menus(menu_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_dd_posts_menu ON dd_menu_posts(menu_id);
            """
        )


# ---------- store helpers ----------

def create_menu(guild_id: int, name: str, title: str, description: str, created_by: int, color: int = COLOR_DEFAULT) -> str:
    clean = name.strip()[:MAX_NAME]
    if not clean:
        raise ValueError("Nome do menu não pode ser vazio.")
    if get_menu_by_name(guild_id, clean):
        raise ValueError("Já existe um menu com esse nome neste servidor.")
    menu_id = _new_id()
    now = _now()
    with _connect() as conn:
        conn.execute(
            """INSERT INTO dd_menus(menu_id,guild_id,name,title,description,color,created_by,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (menu_id, guild_id, clean, title.strip()[:MAX_TITLE], description.strip()[:MAX_PANEL_DESC], int(color), created_by, now, now),
        )
    return menu_id


def get_menu(menu_id: str) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM dd_menus WHERE menu_id=?", (menu_id,)).fetchone()


def get_menu_by_name(guild_id: int, name: str) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM dd_menus WHERE guild_id=? AND lower(name)=lower(?)",
            (guild_id, name.strip()),
        ).fetchone()


def list_menus(guild_id: int) -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM dd_menus WHERE guild_id=? ORDER BY updated_at DESC, name ASC", (guild_id,)).fetchall()


def list_all_menus() -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM dd_menus ORDER BY guild_id, menu_id").fetchall()


def update_menu(menu_id: str, *, name: str | None = None, title: str | None = None, description: str | None = None, color: int | None = None) -> None:
    menu = get_menu(menu_id)
    if not menu:
        return
    now = _now()
    with _connect() as conn:
        conn.execute(
            "UPDATE dd_menus SET name=?, title=?, description=?, color=?, updated_at=? WHERE menu_id=?",
            (
                (name if name is not None else str(menu["name"])).strip()[:MAX_NAME],
                (title if title is not None else str(menu["title"])).strip()[:MAX_TITLE],
                (description if description is not None else str(menu["description"])).strip()[:MAX_PANEL_DESC],
                int(color if color is not None else menu["color"]),
                now,
                menu_id,
            ),
        )


def delete_menu(menu_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM dd_menus WHERE menu_id=?", (menu_id,))
        conn.execute("DELETE FROM dd_menu_options WHERE menu_id=?", (menu_id,))
        conn.execute("DELETE FROM dd_menu_posts WHERE menu_id=?", (menu_id,))


def list_options(menu_id: str) -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM dd_menu_options WHERE menu_id=? ORDER BY position ASC, created_at ASC, option_id ASC",
            (menu_id,),
        ).fetchall()


def get_option(option_id: str) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM dd_menu_options WHERE option_id=?", (option_id,)).fetchone()


def add_option(menu_id: str, label: str, response_text: str, emoji: str | None = None, description: str | None = None) -> str:
    option_id = _new_id()
    now = _now()
    with _connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM dd_menu_options WHERE menu_id=?", (menu_id,)).fetchone()[0]
        if int(count) >= MAX_OPTIONS:
            raise ValueError(f"Limite do Discord atingido: máximo {MAX_OPTIONS} opções por menu.")
        row = conn.execute("SELECT COALESCE(MAX(position), -1) AS p FROM dd_menu_options WHERE menu_id=?", (menu_id,)).fetchone()
        pos = int(row["p"]) + 1
        conn.execute(
            """INSERT INTO dd_menu_options(option_id,menu_id,label,emoji,description,response_text,position,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (option_id, menu_id, label.strip()[:MAX_OPTION_LABEL], (emoji.strip()[:64] if emoji and emoji.strip() else None),
             (description.strip()[:MAX_OPTION_DESC] if description and description.strip() else None),
             response_text.strip()[:MAX_RESPONSE], pos, now, now),
        )
        conn.execute("UPDATE dd_menus SET updated_at=? WHERE menu_id=?", (now, menu_id))
    return option_id


def update_option(option_id: str, *, label: str | None = None, emoji: str | None = ..., description: str | None = ..., response_text: str | None = None) -> None:  # type: ignore[assignment]
    opt = get_option(option_id)
    if not opt:
        return
    now = _now()
    new_emoji = opt["emoji"] if emoji is ... else (emoji.strip()[:64] if isinstance(emoji, str) and emoji.strip() else None)
    new_desc = opt["description"] if description is ... else (description.strip()[:MAX_OPTION_DESC] if isinstance(description, str) and description.strip() else None)
    with _connect() as conn:
        conn.execute(
            """UPDATE dd_menu_options SET label=?, emoji=?, description=?, response_text=?, updated_at=? WHERE option_id=?""",
            (
                (label if label is not None else str(opt["label"])).strip()[:MAX_OPTION_LABEL],
                new_emoji,
                new_desc,
                (response_text if response_text is not None else str(opt["response_text"])).strip()[:MAX_RESPONSE],
                now,
                option_id,
            ),
        )
        conn.execute("UPDATE dd_menus SET updated_at=? WHERE menu_id=?", (now, str(opt["menu_id"])))


def delete_option(option_id: str) -> None:
    opt = get_option(option_id)
    if not opt:
        return
    menu_id = str(opt["menu_id"])
    with _connect() as conn:
        conn.execute("DELETE FROM dd_menu_options WHERE option_id=?", (option_id,))
        conn.execute("UPDATE dd_menus SET updated_at=? WHERE menu_id=?", (_now(), menu_id))


def add_post(menu_id: str, guild_id: int, channel_id: int, message_id: int) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO dd_menu_posts(menu_id,guild_id,channel_id,message_id) VALUES(?,?,?,?)",
            (menu_id, guild_id, channel_id, message_id),
        )


def list_posts(menu_id: str) -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM dd_menu_posts WHERE menu_id=?", (menu_id,)).fetchall()


def remove_post(menu_id: str, channel_id: int, message_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM dd_menu_posts WHERE menu_id=? AND channel_id=? AND message_id=?", (menu_id, channel_id, message_id))


# ---------- ui helpers ----------

def can_manage_menus(interaction: discord.Interaction) -> bool:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False
    p = interaction.user.guild_permissions
    return bool(p.administrator or p.manage_guild)


def _color(raw: str | None) -> int:
    raw = (raw or "").strip()
    if not raw:
        return COLOR_DEFAULT
    raw = raw.lstrip("#")
    try:
        val = int(raw, 16)
    except ValueError:
        return COLOR_DEFAULT
    return max(0, min(0xFFFFFF, val))


def _parse_emoji(raw: str | None) -> Optional[discord.PartialEmoji | str]:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return raw[:64]


def _menu_embed(menu: sqlite3.Row) -> discord.Embed:
    embed = discord.Embed(
        title=str(menu["title"])[:MAX_TITLE],
        description=str(menu["description"])[:MAX_PANEL_DESC],
        color=discord.Color(int(menu["color"])),
    )
    embed.set_footer(text="King XF • Selecione uma opção abaixo para receber a resposta no privado.")
    return embed


def _build_options(menu_id: str) -> list[discord.SelectOption]:
    opts = list_options(menu_id)[:MAX_OPTIONS]
    result: list[discord.SelectOption] = []
    for row in opts:
        emoji = _parse_emoji(row["emoji"])
        label = str(row["label"])[:MAX_OPTION_LABEL] or "Opção"
        desc = (str(row["description"])[:MAX_OPTION_DESC] if row["description"] else None)
        value = str(row["option_id"])
        try:
            if emoji is not None:
                result.append(discord.SelectOption(label=label, value=value, description=desc, emoji=emoji))
            else:
                result.append(discord.SelectOption(label=label, value=value, description=desc))
        except Exception:
            result.append(discord.SelectOption(label=label, value=value))
    return result

# ---------- persistent public view ----------

class DropdownMenuSelect(discord.ui.Select):
    def __init__(self, menu_id: str):
        self.menu_id = menu_id
        options = _build_options(menu_id)
        disabled = False
        placeholder = "Selecione uma opção..."
        if not options:
            options = [discord.SelectOption(label="Nenhuma opção configurada", value="__none__")]
            disabled = True
            placeholder = "Menu sem opções no momento"
        super().__init__(
            placeholder=placeholder,
            min_values=1,
            max_values=1,
            options=options[:MAX_OPTIONS],
            custom_id=f"{CUSTOM_ID_PREFIX}{menu_id}",
            disabled=disabled,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        if value == "__none__":
            await interaction.response.send_message("Este menu ainda não possui opções configuradas.", ephemeral=True)
            return
        opt = get_option(value)
        menu = get_menu(self.menu_id)
        if not menu:
            # Menu deleted after view was registered
            await interaction.response.send_message("Este menu não está mais disponível.", ephemeral=True)
            return
        if not opt or str(opt["menu_id"]) != self.menu_id:
            await interaction.response.send_message("Esta opção não está mais disponível. Tente abrir o menu novamente.", ephemeral=True)
            return
        response_text = str(opt["response_text"]).strip() or "Sem resposta configurada."
        # Ephemeral = only the clicking user sees it
        try:
            await interaction.response.send_message(response_text[:2000], ephemeral=True)
        except discord.InteractionResponded:
            await interaction.followup.send(response_text[:2000], ephemeral=True)
        except discord.NotFound:
            # interaction expired; nothing safe to do
            logger.warning("Dropdown interaction expired for menu %s option %s", self.menu_id, value)
        except discord.HTTPException:
            logger.exception("Failed to send dropdown response for menu %s", self.menu_id)


class DropdownMenuView(discord.ui.View):
    """Persistent public view. timeout=None and stable custom_id per menu."""
    def __init__(self, menu_id: str):
        super().__init__(timeout=None)
        self.menu_id = menu_id
        self.add_item(DropdownMenuSelect(menu_id))


# ---------- admin modals ----------

class MenuCreateModal(discord.ui.Modal, title="Criar menu dropdown"):
    name = discord.ui.TextInput(label="Nome interno (único)", placeholder="ex: atendimento", max_length=MAX_NAME)
    menu_title = discord.ui.TextInput(label="Título do painel", placeholder="ex: Central de Atendimento", max_length=MAX_TITLE)
    menu_description = discord.ui.TextInput(label="Descrição do painel", style=discord.TextStyle.paragraph, max_length=MAX_PANEL_DESC)
    color = discord.ui.TextInput(label="Cor (hex, opcional)", required=False, max_length=7, placeholder="#B30000")

    def __init__(self, cog: "DropdownMenusCog"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Você precisa da permissão **Gerenciar Servidor**.", ephemeral=True)
            return
        guild = interaction.guild
        existing = get_menu_by_name(guild.id, str(self.name.value))
        if existing:
            await interaction.response.send_message(f"Já existe um menu com o nome `{self.name.value}` neste servidor.", ephemeral=True)
            return
        count = len(list_menus(guild.id))
        if count >= MAX_MENUS_PER_GUILD:
            await interaction.response.send_message(f"Limite de {MAX_MENUS_PER_GUILD} menus por servidor atingido.", ephemeral=True)
            return
        try:
            menu_id = create_menu(guild.id, str(self.name.value), str(self.menu_title.value), str(self.menu_description.value), interaction.user.id, _color(str(self.color.value)))
        except ValueError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return
        # Register persistent view immediately (empty until options added)
        self.cog.register_menu_view(menu_id)
        menu = get_menu(menu_id)
        await interaction.response.send_message(
            f"✅ Menu **{menu['name']}** criado (ID `{menu_id}`). Agora adicione opções pelo `/dropdashbord` (categoria **Dropdown Menus** → Adicionar opção).",
            ephemeral=True,
        )


class MenuEditModal(discord.ui.Modal, title="Editar menu"):
    name = discord.ui.TextInput(label="Nome interno", max_length=MAX_NAME)
    menu_title = discord.ui.TextInput(label="Título do painel", max_length=MAX_TITLE)
    menu_description = discord.ui.TextInput(label="Descrição do painel", style=discord.TextStyle.paragraph, max_length=MAX_PANEL_DESC)
    color = discord.ui.TextInput(label="Cor (hex)", required=False, max_length=7)

    def __init__(self, cog: "DropdownMenusCog", menu_id: str):
        super().__init__()
        self.cog = cog
        self.menu_id = menu_id
        menu = get_menu(menu_id)
        if menu:
            self.name.default = str(menu["name"])
            self.menu_title.default = str(menu["title"])
            self.menu_description.default = str(menu["description"])
            try:
                self.color.default = f"#{int(menu['color']):06X}"
            except Exception:
                self.color.default = "#B30000"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Você precisa da permissão **Gerenciar Servidor**.", ephemeral=True)
            return
        menu = get_menu(self.menu_id)
        if not menu or int(menu["guild_id"]) != interaction.guild.id:
            await interaction.response.send_message("Menu não encontrado.", ephemeral=True)
            return
        new_name = str(self.name.value).strip()
        other = get_menu_by_name(interaction.guild.id, new_name)
        if other and str(other["menu_id"]) != self.menu_id:
            await interaction.response.send_message(f"Já existe outro menu com o nome `{new_name}`.", ephemeral=True)
            return
        update_menu(self.menu_id, name=new_name, title=str(self.menu_title.value), description=str(self.menu_description.value), color=_color(str(self.color.value)))
        await self.cog.refresh_menu_posts(interaction.client, self.menu_id)
        await interaction.response.send_message(f"✅ Menu **{new_name}** atualizado (mensagens publicadas atualizadas quando possível).", ephemeral=True)


class OptionAddModal(discord.ui.Modal, title="Adicionar opção"):
    label = discord.ui.TextInput(label="Nome da opção (label)", max_length=MAX_OPTION_LABEL, placeholder="ex: Loja")
    emoji = discord.ui.TextInput(label="Emoji (opcional)", required=False, max_length=64, placeholder="ex: 🛒")
    description = discord.ui.TextInput(label="Descrição curta (opcional)", required=False, max_length=MAX_OPTION_DESC)
    response_text = discord.ui.TextInput(label="Resposta privada (somente para quem clicar)", style=discord.TextStyle.paragraph, max_length=MAX_RESPONSE)

    def __init__(self, cog: "DropdownMenusCog", menu_id: str):
        super().__init__()
        self.cog = cog
        self.menu_id = menu_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Você precisa da permissão **Gerenciar Servidor**.", ephemeral=True)
            return
        menu = get_menu(self.menu_id)
        if not menu or int(menu["guild_id"]) != interaction.guild.id:
            await interaction.response.send_message("Menu não encontrado.", ephemeral=True)
            return
        opts = list_options(self.menu_id)
        if len(opts) >= MAX_OPTIONS:
            await interaction.response.send_message(f"Limite do Discord: {MAX_OPTIONS} opções por menu.", ephemeral=True)
            return
        try:
            add_option(self.menu_id, str(self.label.value), str(self.response_text.value), str(self.emoji.value), str(self.description.value))
        except ValueError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return
        self.cog.register_menu_view(self.menu_id, force_refresh=True)  # refresh view with new options
        await self.cog.refresh_menu_posts(interaction.client, self.menu_id)
        await interaction.response.send_message(f"✅ Opção **{self.label.value}** adicionada ao menu **{menu['name']}**.", ephemeral=True)


class OptionEditModal(discord.ui.Modal, title="Editar opção"):
    label = discord.ui.TextInput(label="Nome da opção", max_length=MAX_OPTION_LABEL)
    emoji = discord.ui.TextInput(label="Emoji (opcional)", required=False, max_length=64)
    description = discord.ui.TextInput(label="Descrição curta (opcional)", required=False, max_length=MAX_OPTION_DESC)
    response_text = discord.ui.TextInput(label="Resposta privada", style=discord.TextStyle.paragraph, max_length=MAX_RESPONSE)

    def __init__(self, cog: "DropdownMenusCog", menu_id: str, option_id: str):
        super().__init__()
        self.cog = cog
        self.menu_id = menu_id
        self.option_id = option_id
        opt = get_option(option_id)
        if opt:
            self.label.default = str(opt["label"])
            self.emoji.default = str(opt["emoji"] or "")
            self.description.default = str(opt["description"] or "")
            self.response_text.default = str(opt["response_text"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Você precisa da permissão **Gerenciar Servidor**.", ephemeral=True)
            return
        opt = get_option(self.option_id)
        if not opt or str(opt["menu_id"]) != self.menu_id:
            await interaction.response.send_message("Opção não encontrada.", ephemeral=True)
            return
        menu = get_menu(self.menu_id)
        if not menu or int(menu["guild_id"]) != interaction.guild.id:
            await interaction.response.send_message("Menu não encontrado.", ephemeral=True)
            return
        update_option(self.option_id, label=str(self.label.value), emoji=str(self.emoji.value), description=str(self.description.value), response_text=str(self.response_text.value))
        self.cog.register_menu_view(self.menu_id, force_refresh=True)
        await self.cog.refresh_menu_posts(interaction.client, self.menu_id)
        await interaction.response.send_message(f"✅ Opção **{self.label.value}** atualizada.", ephemeral=True)


class MenuNameActionModal(discord.ui.Modal, title="Menu dropdown"):
    nome = discord.ui.TextInput(label="Nome interno do menu", placeholder="ex: atendimento", max_length=MAX_NAME)

    def __init__(self, cog: "DropdownMenusCog", action: str):
        super().__init__()
        self.cog = cog
        self.action = action
        titles = {
            "info": "Ver info do menu",
            "add_option": "Adicionar opção ao menu",
            "publish": "Publicar menu",
            "delete": "Excluir menu",
        }
        self.title = titles.get(action, "Menu dropdown")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.cog._ensure_admin(interaction):
            return
        assert interaction.guild is not None
        nome = str(self.nome.value).strip()
        menu = get_menu_by_name(interaction.guild.id, nome)
        if not menu:
            await self.cog._safe_ephemeral(interaction, f"Menu `{nome}` não encontrado.")
            return
        menu_id = str(menu["menu_id"])

        if self.action == "info":
            await self.cog._safe_ephemeral(interaction, embed=_menu_summary_embed(interaction.guild, menu))
            return

        if self.action == "add_option":
            if len(list_options(menu_id)) >= MAX_OPTIONS:
                await self.cog._safe_ephemeral(interaction, f"Este menu já atingiu o limite de {MAX_OPTIONS} opções.")
                return
            await interaction.response.send_modal(OptionAddModal(self.cog, menu_id))
            return

        if self.action == "publish":
            if not list_options(menu_id):
                await self.cog._safe_ephemeral(interaction, "Adicione pelo menos 1 opção antes de publicar.")
                return
            self.cog.register_menu_view(menu_id)
            await self.cog._safe_ephemeral(interaction, f"Selecione o canal para publicar **{menu['name']}**:", view=ChannelSelectView(self.cog, menu_id))
            return

        if self.action == "delete":
            await self.cog._safe_ephemeral(
                interaction,
                f"Confirma excluir o menu **{menu['name']}** (`{menu['menu_id']}`)? Isso remove opções e desativa o funcionamento.",
                view=ConfirmDeleteMenuView(self.cog, menu_id),
            )
            return

        await self.cog._safe_ephemeral(interaction, "Ação desconhecida.")


# ---------- admin dashboard ----------

def _menu_summary_embed(guild: discord.Guild, menu: sqlite3.Row | None) -> discord.Embed:
    if not menu:
        embed = discord.Embed(title="Menus Dropdown — King XF", description="Nenhum menu selecionado. Crie um menu ou selecione um existente.", color=discord.Color.blurple())
        embed.set_footer(text="Apenas administradores (Gerenciar Servidor) podem configurar.")
        return embed
    opts = list_options(str(menu["menu_id"]))
    lines = []
    for i, o in enumerate(opts, 1):
        emoji = f"{o['emoji']} " if o['emoji'] else ""
        lines.append(f"{i}. {emoji}**{o['label']}**" + (f" — {o['description']}" if o['description'] else ""))
    desc = str(menu["description"])
    embed = discord.Embed(title=f"Menu: {menu['name']}", color=discord.Color(int(menu["color"])))
    embed.add_field(name="Título do painel", value=str(menu["title"])[:1024], inline=False)
    embed.add_field(name="Descrição do painel", value=(desc[:1024] if desc else "(vazia)"), inline=False)
    embed.add_field(name=f"Opções ({len(opts)}/{MAX_OPTIONS})", value=("\n".join(lines)[:1024] if lines else "Nenhuma opção. Adicione opções para o menu funcionar."), inline=False)
    posts = list_posts(str(menu["menu_id"]))
    embed.add_field(name="Publicações", value=str(len(posts)), inline=True)
    embed.add_field(name="Menu ID", value=f"`{menu['menu_id']}`", inline=True)
    embed.set_footer(text="Use o seletor para gerenciar. Respostas são privadas (ephemeral).")
    return embed


class MenuSelectForDashboard(discord.ui.Select):
    def __init__(self, cog: "DropdownMenusCog", guild: discord.Guild, selected_menu_id: str | None):
        self.cog = cog
        menus = list_menus(guild.id)[:25]
        options: list[discord.SelectOption] = []
        if not menus:
            options = [discord.SelectOption(label="Nenhum menu (crie um)", value="__none__")]
            super().__init__(placeholder="Nenhum menu criado ainda", min_values=1, max_values=1, options=options, disabled=True, row=0)
            return
        for m in menus:
            options.append(discord.SelectOption(label=str(m["name"])[:100], value=str(m["menu_id"]), description=str(m["title"])[:100], default=(str(m["menu_id"]) == selected_menu_id)))
        super().__init__(placeholder="Selecione um menu para gerenciar...", min_values=1, max_values=1, options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        menu_id = self.values[0]
        if menu_id == "__none__":
            await interaction.response.defer()
            return
        menu = get_menu(menu_id)
        view = DropdownDashboardView(self.cog, interaction.guild, menu_id)
        await interaction.response.edit_message(embed=_menu_summary_embed(interaction.guild, menu), view=view)


class MenuActionSelect(discord.ui.Select):
    def __init__(self, cog: "DropdownMenusCog", guild: discord.Guild, menu_id: str | None):
        self.cog = cog
        self.menu_id = menu_id
        opts = [
            discord.SelectOption(label="Criar novo menu", value="create", emoji="➕", description="Cria um novo menu dropdown"),
            discord.SelectOption(label="Editar menu selecionado", value="edit_menu", emoji="✏️", description="Altera título, descrição, nome, cor"),
            discord.SelectOption(label="Adicionar opção", value="add_option", emoji="🧩", description="Adiciona uma opção ao menu"),
            discord.SelectOption(label="Editar opção", value="edit_option", emoji="🛠️", description="Edita uma opção existente"),
            discord.SelectOption(label="Remover opção", value="del_option", emoji="🗑️", description="Remove uma opção do menu"),
            discord.SelectOption(label="Pré-visualizar", value="preview", emoji="👁️", description="Vê como o menu público ficará"),
            discord.SelectOption(label="Publicar no canal", value="publish", emoji="📨", description="Envia o menu para o canal escolhido"),
            discord.SelectOption(label="Atualizar mensagens", value="refresh", emoji="🔄", description="Atualiza as mensagens publicadas"),
            discord.SelectOption(label="Excluir menu", value="delete_menu", emoji="❌", description="Exclui o menu e suas opções"),
        ]
        super().__init__(placeholder="Ação de gerenciamento...", min_values=1, max_values=1, options=opts, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Você precisa da permissão **Gerenciar Servidor**.", ephemeral=True)
            return
        action = self.values[0]
        guild = interaction.guild
        menu = get_menu(self.menu_id) if self.menu_id else None

        if action == "create":
            await interaction.response.send_modal(MenuCreateModal(self.cog))
            return

        if not menu or int(menu["guild_id"]) != guild.id:
            await interaction.response.send_message("Selecione um menu válido primeiro.", ephemeral=True)
            return

        if action == "edit_menu":
            await interaction.response.send_modal(MenuEditModal(self.cog, str(menu["menu_id"])))
            return
        if action == "add_option":
            await interaction.response.send_modal(OptionAddModal(self.cog, str(menu["menu_id"])))
            return
        if action == "edit_option":
            opts = list_options(str(menu["menu_id"]))
            if not opts:
                await interaction.response.send_message("Este menu não tem opções para editar.", ephemeral=True)
                return
            await interaction.response.send_message(view=OptionPickView(self.cog, str(menu["menu_id"]), mode="edit"), ephemeral=True)
            return
        if action == "del_option":
            opts = list_options(str(menu["menu_id"]))
            if not opts:
                await interaction.response.send_message("Este menu não tem opções para remover.", ephemeral=True)
                return
            await interaction.response.send_message(view=OptionPickView(self.cog, str(menu["menu_id"]), mode="delete"), ephemeral=True)
            return
        if action == "preview":
            opts = list_options(str(menu["menu_id"]))
            if not opts:
                await interaction.response.send_message("Adicione pelo menos 1 opção antes de pré-visualizar.", ephemeral=True)
                return
            self.cog.register_menu_view(str(menu["menu_id"]), force_refresh=True)
            await interaction.response.send_message(
                content="👁️ **Prévia (somente você está vendo):**",
                embed=_menu_embed(menu),
                view=DropdownMenuView(str(menu["menu_id"])),
                ephemeral=True,
            )
            return
        if action == "publish":
            await interaction.response.send_message(
                f"Selecione o canal para publicar o menu **{menu['name']}**:",
                view=PublishChannelView(self.cog, str(menu["menu_id"])),
                ephemeral=True,
            )
            return
        if action == "refresh":
            await interaction.response.defer(ephemeral=True, thinking=True)
            ok, fail = await self.cog.refresh_menu_posts(interaction.client, str(menu["menu_id"]))
            await interaction.followup.send(f"🔄 Atualização concluída. Sucesso: {ok} | Falhas/removidas: {fail}.", ephemeral=True)
            return
        if action == "delete_menu":
            await interaction.response.send_message(
                f"Confirma excluir o menu **{menu['name']}** (`{menu['menu_id']}`)? Isso remove opções e para de responder nas mensagens já publicadas.",
                view=ConfirmDeleteMenuView(self.cog, str(menu["menu_id"])),
                ephemeral=True,
            )
            return


class PublishChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, cog: "DropdownMenusCog", menu_id: str):
        super().__init__(placeholder="Escolha o canal...", channel_types=[discord.ChannelType.text, discord.ChannelType.news], min_values=1, max_values=1)
        self.cog = cog
        self.menu_id = menu_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        menu = get_menu(self.menu_id)
        if not menu or int(menu["guild_id"]) != interaction.guild.id:
            await interaction.response.send_message("Menu não encontrado.", ephemeral=True)
            return
        channel = self.values[0].resolve() or interaction.guild.get_channel(self.values[0].id)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            # try fetch
            try:
                channel = await interaction.guild.fetch_channel(self.values[0].id)
            except Exception:
                channel = None
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message("Canal inválido. Escolha um canal de texto.", ephemeral=True)
            return
        me = interaction.guild.me
        perms = channel.permissions_for(me) if me else None
        if perms is None or not perms.send_messages or not perms.embed_links:
            await interaction.response.send_message("Não tenho permissão para enviar mensagens/embeds nesse canal.", ephemeral=True)
            return
        opts = list_options(self.menu_id)
        if not opts:
            await interaction.response.send_message("Adicione pelo menos 1 opção antes de publicar o menu.", ephemeral=True)
            return
        self.cog.register_menu_view(self.menu_id)
        try:
            msg = await channel.send(embed=_menu_embed(menu), view=DropdownMenuView(self.menu_id))
        except discord.Forbidden:
            await interaction.response.send_message("Sem permissão para enviar no canal selecionado.", ephemeral=True)
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Falha ao publicar: {e}", ephemeral=True)
            return
        add_post(self.menu_id, interaction.guild.id, channel.id, msg.id)
        await interaction.response.send_message(f"✅ Menu **{menu['name']}** publicado em {channel.mention}.", ephemeral=True)


class PublishChannelView(discord.ui.View):
    def __init__(self, cog: "DropdownMenusCog", menu_id: str):
        super().__init__(timeout=120)
        self.add_item(PublishChannelSelect(cog, menu_id))


class OptionPickSelect(discord.ui.Select):
    def __init__(self, cog: "DropdownMenusCog", menu_id: str, mode: str):
        self.cog = cog
        self.menu_id = menu_id
        self.mode = mode  # 'edit' | 'delete'
        opts_rows = list_options(menu_id)[:25]
        options = []
        for o in opts_rows:
            label = str(o["label"])[:100]
            desc = (str(o["response_text"])[:100]).replace("\n", " ")
            options.append(discord.SelectOption(label=label, value=str(o["option_id"]), description=desc or None, emoji=_parse_emoji(o["emoji"]) if o["emoji"] else None))
        if not options:
            options = [discord.SelectOption(label="(sem opções)", value="__none__")]
        super().__init__(placeholder="Escolha a opção...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        opt_id = self.values[0]
        if opt_id == "__none__":
            await interaction.response.send_message("Nenhuma opção.", ephemeral=True)
            return
        opt = get_option(opt_id)
        if not opt or str(opt["menu_id"]) != self.menu_id:
            await interaction.response.send_message("Opção não encontrada.", ephemeral=True)
            return
        if self.mode == "edit":
            await interaction.response.send_modal(OptionEditModal(self.cog, self.menu_id, opt_id))
            return
        # delete
        label = str(opt["label"])
        delete_option(opt_id)
        self.cog.register_menu_view(self.menu_id, force_refresh=True)
        await self.cog.refresh_menu_posts(interaction.client, self.menu_id)
        await interaction.response.send_message(f"🗑️ Opção **{label}** removida.", ephemeral=True)


class OptionPickView(discord.ui.View):
    def __init__(self, cog: "DropdownMenusCog", menu_id: str, mode: str):
        super().__init__(timeout=120)
        self.add_item(OptionPickSelect(cog, menu_id, mode))


class ConfirmDeleteMenuView(discord.ui.View):
    def __init__(self, cog: "DropdownMenusCog", menu_id: str):
        super().__init__(timeout=60)
        self.cog = cog
        self.menu_id = menu_id

    @discord.ui.button(label="Confirmar exclusão", style=discord.ButtonStyle.danger, emoji="❌")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not can_manage_menus(interaction) or interaction.guild is None:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        menu = get_menu(self.menu_id)
        if not menu:
            await interaction.response.send_message("Menu já não existe.", ephemeral=True)
            return
        name = str(menu["name"])
        delete_menu(self.menu_id)
        # drop persistent view registration so the bot stops serving this custom_id
        self.cog._views.pop(self.menu_id, None)
        await interaction.response.send_message(f"✅ Menu **{name}** excluído. Mensagens já publicadas ficarão inativas.", ephemeral=True)
        self.stop()

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message("Cancelado.", ephemeral=True)
        self.stop()


class DropdownDashboardView(discord.ui.View):
    def __init__(self, cog: "DropdownMenusCog", guild: discord.Guild, menu_id: str | None):
        super().__init__(timeout=300)
        self.add_item(MenuSelectForDashboard(cog, guild, menu_id))
        self.add_item(MenuActionSelect(cog, guild, menu_id))


# ---------- Cog ----------

class DropdownMenusCog(commands.Cog):
    """Configurable dropdown menus with per-option private (ephemeral) replies."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._views: dict[str, DropdownMenuView] = {}

    def register_menu_view(self, menu_id: str, *, force_refresh: bool = False) -> None:
        if menu_id in self._views and not force_refresh:
            return
        view = DropdownMenuView(menu_id)
        old = self._views.get(menu_id)
        self._views[menu_id] = view
        # Update existing registered view in place so dispatch uses current options.
        if old is not None:
            try:
                old.clear_items()
                for item in view.children:
                    old.add_item(item)
                view = old
                self._views[menu_id] = old
            except Exception:
                pass
        self.bot.add_view(view)

    def refresh_registered_view(self, menu_id: str) -> None:
        self.register_menu_view(menu_id, force_refresh=True)

    def register_all_views(self) -> int:
        init_db()
        count = 0
        for row in list_all_menus():
            mid = str(row["menu_id"])
            if mid not in self._views:
                self.register_menu_view(mid)
                count += 1
        return count

    async def cog_load(self) -> None:
        n = self.register_all_views()
        logger.info("DropdownMenus: registered %s persistent menu view(s)", n)

    async def refresh_menu_posts(self, client: discord.Client, menu_id: str) -> tuple[int, int]:
        """Edit published messages for this menu to reflect current title/desc/options. Returns (ok, fail)."""
        menu = get_menu(menu_id)
        posts = list_posts(menu_id)
        ok = fail = 0
        if not menu:
            for p in posts:
                remove_post(menu_id, int(p["channel_id"]), int(p["message_id"]))
            return (0, len(posts))
        self.refresh_registered_view(menu_id)
        view = DropdownMenuView(menu_id)
        embed = _menu_embed(menu)
        for p in posts:
            channel_id = int(p["channel_id"]); message_id = int(p["message_id"])
            channel = client.get_channel(channel_id)
            if channel is None:
                try:
                    channel = await client.fetch_channel(channel_id)
                except Exception:
                    channel = None
            if channel is None or not hasattr(channel, "fetch_message"):
                remove_post(menu_id, channel_id, message_id); fail += 1; continue
            try:
                msg = await channel.fetch_message(message_id)
                await msg.edit(embed=embed, view=view)
                ok += 1
            except discord.NotFound:
                remove_post(menu_id, channel_id, message_id); fail += 1
            except (discord.Forbidden, discord.HTTPException):
                fail += 1
        return (ok, fail)

    async def _ensure_admin(self, interaction: discord.Interaction) -> bool:
        if not can_manage_menus(interaction):
            msg = "Você precisa da permissão **Gerenciar Servidor** para usar este comando."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
            return False
        if interaction.guild is None:
            msg = "Use este comando em um servidor."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
            return False
        return True

    async def _safe_ephemeral(self, interaction: discord.Interaction, content: str = "", *, embed: discord.Embed | None = None, view: discord.ui.View | None = None) -> None:
        kwargs: dict[str, Any] = {"ephemeral": True}
        if content:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        if view is not None:
            kwargs["view"] = view
        if interaction.response.is_done():
            await interaction.followup.send(**kwargs)
        else:
            await interaction.response.send_message(**kwargs)

    # ---- Public API used by /dropdashbord hub (no standalone slash commands) ----
    async def open_painel(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        assert interaction.guild is not None
        menus = list_menus(interaction.guild.id)
        selected = menus[0] if menus else None
        menu_id = str(selected["menu_id"]) if selected else None
        await self._safe_ephemeral(interaction, embed=_menu_summary_embed(interaction.guild, selected), view=DropdownDashboardView(self, interaction.guild, menu_id))

    async def open_create(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        await interaction.response.send_modal(MenuCreateModal(self))

    async def send_list(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        assert interaction.guild is not None
        menus = list_menus(interaction.guild.id)
        if not menus:
            await self._safe_ephemeral(interaction, "Nenhum menu configurado. Use **Criar menu** no /dropdashbord (categoria Dropdown).")
            return
        lines = []
        for m in menus[:25]:
            opts = list_options(str(m["menu_id"]))
            lines.append(f"• **{m['name']}** (`{m['menu_id']}`) — {len(opts)} opção(ões) — \"{str(m['title'])[:50]}\"")
        embed = discord.Embed(title="Menus Dropdown configurados", description="\n".join(lines)[:3900], color=discord.Color.blurple())
        embed.set_footer(text=f"Total: {len(menus)} menu(s)")
        await self._safe_ephemeral(interaction, embed=embed)

    async def prompt_info(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        await interaction.response.send_modal(MenuNameActionModal(self, action="info"))

    async def prompt_add_option(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        await interaction.response.send_modal(MenuNameActionModal(self, action="add_option"))

    async def prompt_publish(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        await interaction.response.send_modal(MenuNameActionModal(self, action="publish"))

    async def prompt_delete(self, interaction: discord.Interaction) -> None:
        if not await self._ensure_admin(interaction):
            return
        await interaction.response.send_modal(MenuNameActionModal(self, action="delete"))


async def setup(bot: commands.Bot) -> None:
    init_db()
    await bot.add_cog(DropdownMenusCog(bot))
