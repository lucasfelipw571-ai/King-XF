import json
import os
import re
from datetime import timedelta
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from core.i18n import add_language_button
from core.auto_translate import install as install_auto_translate

PROJECT_DIR = Path(__file__).resolve().parent
COMMANDS_FILE = PROJECT_DIR / "custom_commands.json"
WARNINGS_FILE = PROJECT_DIR / "moderation_warnings.json"
CHANNEL_LOCKS_FILE = PROJECT_DIR / "channel_locks.json"
load_dotenv(PROJECT_DIR / ".env", override=True)
install_auto_translate()

def read_id(variable_name: str) -> int:
    value = os.getenv(variable_name, "").strip()
    if not value:
        return 0
    if not value.isdigit():
        raise RuntimeError(f"{variable_name} must contain only numbers.")
    return int(value)


TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID = read_id("GUILD_ID")
STAFF_CHANNEL_ID = read_id("STAFF_CHANNEL_ID")
MOD_LOG_CHANNEL_ID = read_id("MOD_LOG_CHANNEL_ID")
LOCK_EXEMPT_ROLE_IDS = (
    1549489822853505084,
    1549490435603300512,
    1569415718854729911,
)
PROTECTED_MODERATION_ROLE_IDS = (
    1549489822853505084,
    1549490435603300512,
    1569415718854729911,
    1549489522969026682,
)

VOTE_EMOJIS = [
    "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣",
    "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟",
]


def load_custom_commands() -> dict[str, str]:
    if not COMMANDS_FILE.exists():
        return {}

    try:
        data = json.loads(COMMANDS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}

    if not isinstance(data, dict):
        return {}

    return {
        str(name): str(response)
        for name, response in data.items()
        if isinstance(name, str) and isinstance(response, str)
    }


def save_custom_commands(data: dict[str, str]) -> None:
    temporary_file = COMMANDS_FILE.with_suffix(".json.tmp")
    temporary_file.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_file.replace(COMMANDS_FILE)


class KingXF(commands.Bot):
    async def sync_commands(self) -> int:
        try:
            if GUILD_ID:
                guild = discord.Object(id=GUILD_ID)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                print(f"Synced {len(synced)} commands to guild {GUILD_ID}.")
                return len(synced)
            synced = await self.tree.sync()
            print(f"Synced {len(synced)} global commands.")
            return len(synced)
        except (app_commands.CommandSyncFailure, discord.HTTPException) as exc:
            print(f"Command sync failed: {exc}")
            return 0

    async def setup_hook(self) -> None:
        for extension in (
            "language_system",
            "ticket_system",
            "invite_tracker",
            "welcome_system",
            "embed_editor",
            "gamification_system",
            "economy_system",
            "server_tools",
            "preventive_moderation",
            "ai_tools",
            "user_memory",
            "python_academy",
            "giveaway_system",
            "dropdown_menus",
        ):
            try:
                await self.load_extension(extension)
            except Exception as exc:
                print(f"Failed to load {extension}: {type(exc).__name__}: {exc}")

        self._consolidate_tree()
        await self.sync_commands()

    def _consolidate_tree(self) -> None:
        # Keep only /dropdashbord as the central hub (dropdown features live inside it).
        keep = {"dropdashbord"}
        for cmd in list(self.tree.get_commands()):
            if cmd.name not in keep:
                self.tree.remove_command(cmd.name)
        if not self.tree.get_command("dropdashbord"):
            self.tree.add_command(dropdashbord)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.invites = True
bot = KingXF(command_prefix="!", intents=intents)


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    original = error.original if isinstance(error, app_commands.CommandInvokeError) else error
    if isinstance(error, app_commands.CheckFailure):
        message = "Você não tem permissão para usar este comando."
    elif isinstance(error, app_commands.CommandOnCooldown):
        message = f"Comando em recarga. Tente de novo em {error.retry_after:.0f}s."
    else:
        name = interaction.command.name if interaction.command else "comando"
        message = f"Falha ao executar /{name}: {str(original)[:350]}"
        print(f"App command error in /{name}: {type(original).__name__}: {original}")

    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass


async def _dd_sync(interaction: discord.Interaction) -> None:
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Apenas administradores podem sincronizar comandos.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    count = await bot.sync_commands()
    if count:
        await interaction.followup.send(f"Sincronizados {count} comandos neste servidor.", ephemeral=True)
    else:
        await interaction.followup.send(
            "Falha na sincronização. Confira o terminal e os comandos registrados.",
            ephemeral=True,
        )


@bot.event
async def on_ready() -> None:
    print(f"King XF is online as {bot.user}.")


def load_json_store(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_json_store(path: Path, data: dict) -> None:
    temporary_file = path.with_suffix(path.suffix + ".tmp")
    temporary_file.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_file.replace(path)


def interaction_has_permission(
    interaction: discord.Interaction,
    permission_name: str,
) -> bool:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    permissions = interaction.user.guild_permissions
    return permissions.administrator or getattr(permissions, permission_name, False)


def can_open_moderation_panel(interaction: discord.Interaction) -> bool:
    return any(
        interaction_has_permission(interaction, permission)
        for permission in (
            "moderate_members",
            "kick_members",
            "ban_members",
            "manage_messages",
            "manage_channels",
        )
    )


def parse_discord_id(value: str) -> int | None:
    value = value.strip()
    mention_match = re.fullmatch(r"<@!?(\d+)>", value)
    if mention_match:
        value = mention_match.group(1)
    return int(value) if value.isdigit() else None


async def send_moderation_log(
    guild: discord.Guild,
    action: str,
    moderator: discord.User | discord.Member,
    target: str,
    reason: str,
    details: str = "",
) -> None:
    if not MOD_LOG_CHANNEL_ID:
        return

    channel = bot.get_channel(MOD_LOG_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(MOD_LOG_CHANNEL_ID)
        except discord.HTTPException:
            return

    if getattr(channel, "guild", None) is None or channel.guild.id != guild.id:
        return

    embed = discord.Embed(
        title=f"Moderation: {action}",
        color=discord.Color.orange(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Moderator", value=f"{moderator} (`{moderator.id}`)", inline=False)
    embed.add_field(name="Target", value=target[:250], inline=False)
    embed.add_field(name="Reason", value=(reason or "No reason provided")[:1000], inline=False)
    if details:
        embed.add_field(name="Details", value=details[:500], inline=False)

    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


async def _dd_poll(interaction: discord.Interaction, title: str, options: str) -> None:
    if not interaction_has_permission(interaction, "manage_messages"):
        await send_interaction_error(
            interaction,
            "You need the `Manage Messages` permission to create a poll.",
        )
        return

    raw_options = [option.strip() for option in options.split("|") if option.strip()]
    seen: set[str] = set()
    poll_options: list[str] = []
    for option in raw_options:
        key = option.casefold()
        if key in seen:
            continue
        seen.add(key)
        poll_options.append(option)

    if len(poll_options) < 2:
        await send_interaction_error(interaction, "Enter at least 2 unique poll options separated by `|`.")
        return
    if len(poll_options) > 10:
        await send_interaction_error(interaction, "Polls support a maximum of 10 options.")
        return

    labels = ["1.", "2.", "3.", "4.", "5.", "6.", "7.", "8.", "9.", "10."]
    reactions = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    lines = [f"{labels[index]} {option}" for index, option in enumerate(poll_options)]

    embed = discord.Embed(
        title=title[:256],
        description="\n".join(lines),
        color=discord.Color.blue(),
    )
    embed.set_footer(text="Vote by reacting below.")

    await interaction.response.send_message(embed=embed)
    message = await interaction.original_response()
    for index in range(len(poll_options)):
        try:
            await message.add_reaction(reactions[index])
        except discord.HTTPException:
            break


async def _dd_request(interaction: discord.Interaction, text: str) -> None:
    if interaction.guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.", ephemeral=True
        )
        return

    ticket_cog = bot.get_cog("TicketCog")
    if ticket_cog is None:
        await interaction.response.send_message(
            "The request system is not available right now.", ephemeral=True
        )
        return

    thread, error = await ticket_cog.create_ticket_thread(
        interaction.guild,
        interaction.user,
        "Staff Request",
        text,
    )
    if error is not None:
        await interaction.response.send_message(error, ephemeral=True)
        return

    await interaction.response.send_message(
        f"Your request was sent to the staff. Ticket: {thread.mention}",
        ephemeral=True,
    )


async def _dd_setcommand(interaction: discord.Interaction, name: str, response: str) -> None:
    if not is_owner(interaction.user):
        await interaction.response.send_message(
            "Only the bot owner can manage custom commands.",
            ephemeral=True,
        )
        return

    if interaction.guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.",
            ephemeral=True,
        )
        return

    saved_name = save_custom_command(interaction.guild.id, name, response)
    embed = build_message_embed(
        "Custom command saved",
        f"Saved `/{saved_name}` for this server.",
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def _dd_custom(interaction: discord.Interaction, name: str) -> None:
    if interaction.guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.",
            ephemeral=True,
        )
        return

    response = get_custom_command(interaction.guild.id, name)
    if response is None:
        await interaction.response.send_message(
            "That custom command does not exist.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(response)


async def _dd_commands(interaction: discord.Interaction) -> None:
    custom_commands = load_custom_commands()

    if not custom_commands:
        await interaction.response.send_message(
            "There are no custom commands yet.", ephemeral=True
        )
        return

    names = sorted(custom_commands)
    lines = [f"`/custom name:{name}`" for name in names]
    message = "Custom commands:\n" + "\n".join(lines)
    if len(message) > 1900:
        message = message[:1850] + "\n…"

    await interaction.response.send_message(message, ephemeral=True)


def _allcommands_category(command: app_commands.Command | app_commands.Group) -> str:
    binding = getattr(command, "binding", None)
    raw = None
    if binding is not None:
        raw = getattr(binding, "qualified_name", None) or getattr(binding, "name", None)
        if not raw:
            cls = binding.__class__.__name__
            # Avoid ugly built-in names
            if cls not in {"NoneType", "object", "type"}:
                raw = cls
    if not raw:
        module = getattr(command, "module", None) or ""
        if module and module not in {"__main__", "bot"}:
            raw = module
        else:
            raw = "Geral"

    raw = str(raw).strip()

    friendly = {
        "KingXF": "🏠 Principal",
        "Bot": "🏠 Principal",
        "Geral": "🏠 Principal",
        "bot": "🏠 Principal",
        "__main__": "🏠 Principal",
        "NoneType": "🏠 Principal",
        "casino": "💰 Economia & Casino",
        "economy": "💰 Economia",
        "economy_system": "💰 Economia",
        "EconomySystem": "💰 Economia",
        "ticket": "🎫 Tickets",
        "TicketSystem": "🎫 Tickets",
        "ticket_system": "🎫 Tickets",
        "invite": "📨 Convites",
        "InviteTracker": "📨 Convites",
        "invite_system": "📨 Convites",
        "welcome": "👋 Boas-vindas",
        "WelcomeSystem": "👋 Boas-vindas",
        "welcome_system": "👋 Boas-vindas",
        "embed": "🧩 Embeds",
        "EmbedEditor": "🧩 Embeds",
        "embed_editor": "🧩 Embeds",
        "ai": "🤖 IA & Memória",
        "ai_system": "🤖 IA & Memória",
        "llm": "🤖 IA & Memória",
        "eventos": "📅 Eventos",
        "events": "📅 Eventos",
        "moderation": "🛡️ Moderação",
        "admin": "🛡️ Administração",
        "config": "⚙️ Configuração",
        "music": "🎵 Música",
        "level": "📈 Níveis",
        "leveling": "📈 Níveis",
        "xp": "📈 Níveis",
    }
    if raw in friendly:
        return friendly[raw]
    lowered = raw.lower()
    for key, label in friendly.items():
        if key.lower() == lowered:
            return label
    # Fallback: prettify class/group/module name
    pretty = re.sub(r"(?<!^)(?=[A-Z])", " ", raw).replace("_", " ").strip().title()
    return f"📁 {pretty}"

def _walk_app_commands(
    commands_list: list[app_commands.Command | app_commands.Group],
    parent: str = "",
) -> list[tuple[str, str, str]]:
    """Return list of (category, qualified_name, description)."""
    found: list[tuple[str, str, str]] = []
    for cmd in sorted(commands_list, key=lambda item: item.name):
        qualified = f"{parent} {cmd.name}".strip()
        if isinstance(cmd, app_commands.Group):
            found.extend(_walk_app_commands(list(cmd.commands), qualified))
        else:
            category = _allcommands_category(cmd)
            desc = (cmd.description or "").strip()
            found.append((category, qualified, desc))
    return found


def _chunk_field_value(lines: list[str], limit: int = 1024) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in lines:
        candidate = line if not current else f"{current}\n{line}"
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        # Single line too long: hard cut
        if len(line) > limit:
            for i in range(0, len(line), limit):
                part = line[i : i + limit]
                if i + limit < len(line):
                    chunks.append(part)
                else:
                    current = part
            if not current:
                current = ""
        else:
            current = line
    if current:
        chunks.append(current)
    return chunks or ["(nenhum)"]


async def _dd_allcommands(interaction: discord.Interaction) -> None:
    text = build_command_index_text()
    await interaction.response.send_message(text, ephemeral=True)


async def _dd_modpanel(interaction: discord.Interaction) -> None:
    if not can_manage_moderation(interaction):
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return
    embed = build_moderation_panel_embed(interaction.guild)
    await interaction.response.send_message(embed=embed, view=ModerationPanelView(), ephemeral=True)


async def _dd_dashboard(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        embed=make_dashboard_embed(interaction.guild),
        view=DashboardView(interaction.guild_id),
    )




async def _dd_lock(interaction: discord.Interaction) -> None:
    if not interaction_has_permission(interaction, "manage_channels"):
        return await send_interaction_error(interaction, "You need the `Manage Channels` permission to use this command.")
    if not isinstance(interaction.channel, discord.TextChannel):
        return await send_interaction_error(interaction, "This command can only be used in a server text channel.")
    if not interaction.guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    await interaction.response.defer(ephemeral=True, thinking=True)
    overwrite = interaction.channel.overwrites_for(interaction.guild.default_role)
    overwrite.send_messages = False
    try:
        await interaction.channel.set_permissions(interaction.guild.default_role, overwrite=overwrite)
    except discord.Forbidden:
        return await interaction.followup.send("I do not have permission to lock this channel.", ephemeral=True)
    except discord.HTTPException:
        return await interaction.followup.send("I could not lock this channel right now.", ephemeral=True)
    await interaction.followup.send(f"Locked {interaction.channel.mention}.", ephemeral=True)

async def _dd_unlock(interaction: discord.Interaction) -> None:
    if not interaction_has_permission(interaction, "manage_channels"):
        return await send_interaction_error(interaction, "You need the `Manage Channels` permission to use this command.")
    if not isinstance(interaction.channel, discord.TextChannel):
        return await send_interaction_error(interaction, "This command can only be used in a server text channel.")
    if not interaction.guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    await interaction.response.defer(ephemeral=True, thinking=True)
    overwrite = interaction.channel.overwrites_for(interaction.guild.default_role)
    overwrite.send_messages = None
    try:
        await interaction.channel.set_permissions(interaction.guild.default_role, overwrite=overwrite)
    except discord.Forbidden:
        return await interaction.followup.send("I do not have permission to unlock this channel.", ephemeral=True)
    except discord.HTTPException:
        return await interaction.followup.send("I could not unlock this channel right now.", ephemeral=True)
    await interaction.followup.send(f"Unlocked {interaction.channel.mention}.", ephemeral=True)

async def _dd_serverinfo(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    embed = discord.Embed(title=f"{guild.name}", color=discord.Color.blurple())
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(name="ID", value=str(guild.id))
    embed.add_field(name="Owner", value=str(guild.owner) if guild.owner else str(guild.owner_id))
    embed.add_field(name="Members", value=str(guild.member_count or len(guild.members)))
    embed.add_field(name="Channels", value=str(len(guild.channels)))
    embed.add_field(name="Roles", value=str(len(guild.roles)))
    embed.add_field(name="Created", value=discord.utils.format_dt(guild.created_at, style="R") if guild.created_at else "n/a")
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_userinfo(interaction: discord.Interaction, member: discord.Member | None) -> None:
    target = member or (interaction.user if isinstance(interaction.user, discord.Member) else None)
    if not target:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    embed = discord.Embed(title=str(target), color=target.color if target.color.value else discord.Color.blurple())
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="ID", value=str(target.id))
    embed.add_field(name="Joined", value=discord.utils.format_dt(target.joined_at, style="R") if target.joined_at else "n/a")
    embed.add_field(name="Created", value=discord.utils.format_dt(target.created_at, style="R"))
    roles = [r.mention for r in target.roles if r.name != "@everyone"]
    embed.add_field(name=f"Roles ({len(roles)})", value=", ".join(roles[:20]) if roles else "None", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_avatar(interaction: discord.Interaction, member: discord.Member | None) -> None:
    target = member or interaction.user
    embed = discord.Embed(title=f"Avatar de {target}", color=discord.Color.blurple())
    embed.set_image(url=target.display_avatar.url)
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_emojis(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    emojis = guild.emojis
    if not emojis:
        return await interaction.response.send_message("Este servidor não tem emojis customizados.", ephemeral=True)
    chunks = []
    line = ""
    for e in emojis:
        s = str(e) + " "
        if len(line) + len(s) > 900:
            chunks.append(line); line = s
        else:
            line += s
    if line: chunks.append(line)
    embed = discord.Embed(title=f"Emojis ({len(emojis)})", description=chunks[0], color=discord.Color.blurple())
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_roles(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    roles = [r.mention for r in guild.roles if r.name != "@everyone"]
    roles.reverse()
    text = ", ".join(roles[:40]) if roles else "Nenhum cargo."
    embed = discord.Embed(title=f"Cargos ({len(roles)})", description=text[:4000], color=discord.Color.blurple())
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_members(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    total = guild.member_count or len(guild.members)
    humans = sum(1 for m in guild.members if not m.bot)
    bots = sum(1 for m in guild.members if m.bot)
    embed = discord.Embed(title="Membros", color=discord.Color.blurple())
    embed.add_field(name="Total", value=str(total))
    embed.add_field(name="Humanos", value=str(humans))
    embed.add_field(name="Bots", value=str(bots))
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_voice(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    active = []
    for vc in guild.voice_channels:
        if vc.members:
            names = ", ".join(m.display_name for m in vc.members[:10])
            active.append(f"🔊 **{vc.name}** ({len(vc.members)}): {names}")
    if not active:
        return await interaction.response.send_message("Ninguém em canais de voz no momento.", ephemeral=True)
    embed = discord.Embed(title="Canais de voz ativos", description="\n".join(active)[:4000], color=discord.Color.blurple())
    await interaction.response.send_message(embed=embed, ephemeral=True)

async def _dd_channels(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return await send_interaction_error(interaction, "This command can only be used in a server.")
    text = [c.mention for c in guild.text_channels[:30]]
    voice = [c.name for c in guild.voice_channels[:20]]
    embed = discord.Embed(title="Canais", color=discord.Color.blurple())
    embed.add_field(name=f"Texto ({len(guild.text_channels)})", value=" ".join(text)[:1024] or "—", inline=False)
    embed.add_field(name=f"Voz ({len(guild.voice_channels)})", value=", ".join(voice)[:1024] or "—", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)



class DropCentralView(discord.ui.View):
    def __init__(self, guild: discord.Guild | None, user_id: int):
        super().__init__(timeout=300)
        self.guild = guild
        self.user_id = user_id
        self.add_item(DropCategorySelect(guild, user_id))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Abra seu proprio /dropdashbord.", ephemeral=True)
            return False
        return True


def _central_embed(guild: discord.Guild | None) -> discord.Embed:
    gname = guild.name if guild else "King XF"
    e = discord.Embed(
        title="King XF — Central de Comandos",
        description=(
            "Tudo do bot em um unico lugar. Selecione uma categoria abaixo para abrir o painel/funcoes.\n\n"
            "**Categorias:** Economia • Cassino • Sorteios • Tickets • Dropdown Menus • Embed Editor • "
            "Boas-vindas • Gamificacao • Convites • Moderacao/Logs • Ferramentas • IA/Memoria • Admin"
        ),
        color=discord.Color.gold(),
    )
    if guild and guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    e.set_footer(text=f"{gname} • /dropdashbord")
    return e


class DropCategorySelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild | None, user_id: int):
        self.guild = guild
        self.user_id = user_id
        options = [
            discord.SelectOption(label="Economia", value="economia", emoji="💰", description="Saldo, daily, work, pay, shop, ranking"),
            discord.SelectOption(label="Cassino/Jogos", value="casino", emoji="🎰", description="Coinflip, roleta, crash, blackjack, etc."),
            discord.SelectOption(label="Sorteios", value="sorteio", emoji="🎉", description="Criar, listar, encerrar, reroll"),
            discord.SelectOption(label="Tickets", value="tickets", emoji="🎫", description="Painel e gestao de tickets"),
            discord.SelectOption(label="Dropdown Menus", value="dropdown", emoji="📂", description="Criar/publicar menus suspensos"),
            discord.SelectOption(label="Embed Editor", value="embed", emoji="📝", description="Criar/editar/publicar embeds"),
            discord.SelectOption(label="Boas-vindas", value="welcome", emoji="👋", description="Configurar boas-vindas/saida"),
            discord.SelectOption(label="Gamificacao", value="games", emoji="🏆", description="Perfil, ranking, missoes, conectar contas"),
            discord.SelectOption(label="Convites", value="invites", emoji="📨", description="Invites, ranking, sync"),
            discord.SelectOption(label="Moderacao/Logs", value="moderacao", emoji="🛡️", description="Mod panel, lock, warn, ban, logs"),
            discord.SelectOption(label="Ferramentas/Util", value="util", emoji="🧰", description="Poll, serverinfo, userinfo, avatar, roles"),
            discord.SelectOption(label="IA & Memoria", value="ia", emoji="🧠", description="Memoria do usuario e status IA"),
            discord.SelectOption(label="Admin", value="admin", emoji="⚙️", description="Sync, comandos custom, modlog, python academy"),
        ]
        super().__init__(placeholder="Escolha uma categoria...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        cat = self.values[0]
        guild = interaction.guild
        user = interaction.user

        if cat == "economia":
            cog = interaction.client.get_cog("EconomySystem")
            if not cog:
                await interaction.response.send_message("Modulo de economia nao carregado.", ephemeral=True); return
            # show compact economy hub
            account = cog.get_account(guild.id, user.id) if guild else None
            bal = account.get("balance", 0) if account else 0
            bank = account.get("bank", 0) if account else 0
            e = discord.Embed(title="💰 Economia", color=discord.Color.gold(),
                description=f"Saldo: **{bal}** coins | Banco: **{bank}** coins\n\nUse os botoes para acoes rapidas. Para comprar, use o menu do shop.")
            view = EconomyHubView(cog, guild, user.id)
            await interaction.response.edit_message(embed=e, view=view); return

        if cat == "casino":
            cog = interaction.client.get_cog("EconomySystem")
            if not cog:
                await interaction.response.send_message("Modulo de economia nao carregado.", ephemeral=True); return
            e = discord.Embed(title="🎰 Cassino", color=discord.Color.from_rgb(245,158,11),
                description="Escolha um jogo abaixo (aposta via modal).")
            await interaction.response.edit_message(embed=e, view=CasinoHubView(cog, guild, user.id)); return

        if cat == "sorteio":
            cog = interaction.client.get_cog("GiveawaySystem")
            if not cog:
                await interaction.response.send_message("Modulo de sorteio nao carregado.", ephemeral=True); return
            # open the giveaway dashboard (same as /giveaway painel)
            if not user.guild_permissions.manage_guild:
                # show public list
                await interaction.response.send_message("Use este menu como admin para gerenciar. (Sem permissao para painel admin)", ephemeral=True); return
            embed = cog._build_dashboard_embed(guild)  # type: ignore
            view = cog._build_dashboard_view(guild.id)  # type: ignore
            await interaction.response.edit_message(embed=embed, view=view); return

        if cat == "tickets":
            cog = interaction.client.get_cog("TicketSystem")
            if not cog:
                await interaction.response.send_message("Modulo de tickets nao carregado.", ephemeral=True); return
            embed = cog.build_dashboard_embed(guild)  # type: ignore
            view = cog.dashboard_view(guild.id) if hasattr(cog, 'dashboard_view') else None
            if view is None:
                # fallback: try common name
                view = getattr(cog, 'DashboardView', None)
                view = view(guild.id) if view else discord.ui.View()
            await interaction.response.edit_message(embed=embed, view=view); return

        if cat == "dropdown":
            cog = interaction.client.get_cog("DropdownMenusCog")
            if not cog:
                await interaction.response.send_message("Modulo dropdown nao carregado.", ephemeral=True); return
            if not user.guild_permissions.manage_guild:
                await interaction.response.send_message("Apenas admins.", ephemeral=True); return
            from dropdown_menus import list_menus, DropdownDashboardView, _menu_summary_embed
            menus = list_menus(guild.id)
            selected = str(menus[0]["menu_id"]) if menus else None
            menu = next((m for m in menus if str(m["menu_id"]) == selected), None) if selected else None
            embed = _menu_summary_embed(guild, menu)
            if not menus:
                embed.description = (embed.description or "") + "\n\nUse **Criar novo menu** no seletor abaixo para começar."
            view = DropdownDashboardView(cog, guild, selected)
            await interaction.response.edit_message(embed=embed, view=view); return

        if cat == "embed":
            cog = interaction.client.get_cog("EmbedEditor")
            if not cog:
                await interaction.response.send_message("Modulo de embed nao carregado.", ephemeral=True); return
            # call its open/dashboard entry
            if hasattr(cog, 'open_editor'):
                await cog.open_editor(interaction)  # type: ignore
            else:
                await interaction.response.send_message("Abra o editor pelo painel (handler interno nao exposto). Use /dropdashbord novamente.", ephemeral=True)
            return

        if cat == "welcome":
            cog = interaction.client.get_cog("WelcomeSystem")
            if not cog:
                await interaction.response.send_message("Modulo welcome nao carregado.", ephemeral=True); return
            if hasattr(cog, 'build_dashboard_embed'):
                e = cog.build_dashboard_embed(guild)  # type: ignore
                v = getattr(cog, 'DashboardView', None)
                view = v(guild.id) if v else discord.ui.View()
                await interaction.response.edit_message(embed=e, view=view); return
            await interaction.response.send_message("Modulo welcome carregado, mas sem painel exposto.", ephemeral=True); return

        if cat == "games":
            cog = interaction.client.get_cog("GamificationSystem")
            if not cog:
                await interaction.response.send_message("Modulo de gamificacao nao carregado.", ephemeral=True); return
            e = discord.Embed(title="🏆 Gamificacao", description="Perfil, ranking, missoes e conexoes.", color=discord.Color.purple())
            await interaction.response.edit_message(embed=e, view=GamesHubView(cog, guild, user.id)); return

        if cat == "invites":
            cog = interaction.client.get_cog("InviteTracker")
            if not cog:
                await interaction.response.send_message("Modulo de convites nao carregado.", ephemeral=True); return
            await interaction.response.edit_message(embed=discord.Embed(title="📨 Convites", description="Escolha uma acao.", color=discord.Color.green()), view=InvitesHubView(cog, guild, user.id)); return

        if cat == "moderacao":
            e = discord.Embed(title="🛡️ Moderacao & Logs", description="Acoes rapidas de moderacao (requer permissao).", color=discord.Color.red())
            await interaction.response.edit_message(embed=e, view=ModHubView(guild, user.id)); return

        if cat == "util":
            e = discord.Embed(title="🧰 Ferramentas & Util", description="Ferramentas do servidor.", color=discord.Color.blurple())
            await interaction.response.edit_message(embed=e, view=UtilHubView(guild, user.id)); return

        if cat == "ia":
            e = discord.Embed(title="🧠 IA & Memoria", description="Gerencie sua memoria e veja o status da IA.", color=discord.Color.teal())
            await interaction.response.edit_message(embed=e, view=MemoryHubView(guild, user.id)); return

        if cat == "admin":
            if not user.guild_permissions.administrator:
                await interaction.response.send_message("Apenas administradores.", ephemeral=True); return
            e = discord.Embed(title="⚙️ Admin", description="Acoes administrativas.", color=discord.Color.dark_grey())
            await interaction.response.edit_message(embed=e, view=AdminHubView(guild, user.id)); return

        await interaction.response.send_message("Categoria nao reconhecida.", ephemeral=True)


# ---- Hub views (compact, delegate to existing handlers/cogs) ----

class EconomyHubView(discord.ui.View):
    def __init__(self, cog, guild, user_id):
        super().__init__(timeout=300); self.cog=cog; self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Saldo", style=discord.ButtonStyle.secondary, emoji="👛")
    async def bal(self, interaction: discord.Interaction, _):
        a=self.cog.get_account(self.guild.id, interaction.user.id)
        await interaction.response.send_message(f"💰 Saldo: **{a.get('balance',0)}** | Banco: **{a.get('bank',0)}**", ephemeral=True)
    @discord.ui.button(label="Daily", style=discord.ButtonStyle.success, emoji="🎁")
    async def daily(self, interaction: discord.Interaction, _):
        # call cog method if exists
        for name in ('claim_daily','daily'):
            fn=getattr(self.cog,name,None)
            if fn:
                try:
                    await fn(interaction); return
                except TypeError:
                    try: await interaction.response.send_message("Use o botao no contexto do comando original (limite da consolidacao).", ephemeral=True); return
                    except: return
        await interaction.response.send_message("Daily indisponivel.", ephemeral=True)
    @discord.ui.button(label="Work", style=discord.ButtonStyle.primary, emoji="🛠️")
    async def work(self, interaction: discord.Interaction, _):
        for name in ('work_cmd','work','do_work'):
            fn=getattr(self.cog,name,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Work: use a opcao no /dropdashbord (acoes economicas) ou tente novamente.", ephemeral=True)
    @discord.ui.button(label="Shop", style=discord.ButtonStyle.primary, emoji="🛒")
    async def shop(self, interaction: discord.Interaction, _):
        for name in ('shop_cmd','shop','open_shop'):
            fn=getattr(self.cog,name,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Shop indisponivel.", ephemeral=True)
    @discord.ui.button(label="Ranking", style=discord.ButtonStyle.secondary, emoji="📊")
    async def rank(self, interaction: discord.Interaction, _):
        for name in ('ranking','ecoranking','leaderboard'):
            fn=getattr(self.cog,name,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Ranking indisponivel.", ephemeral=True)


class CasinoHubView(discord.ui.View):
    def __init__(self, cog, guild, user_id):
        super().__init__(timeout=300); self.cog=cog; self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    async def _call(self, interaction, names):
        for name in names:
            fn=getattr(self.cog,name,None)
            if fn:
                try: await fn(interaction); return
                except Exception: continue
        await interaction.response.send_message("Abra o /dropdashbord e use esta acao pelo painel do modulo (ou verifique o modulo).", ephemeral=True)
    @discord.ui.button(label="Coinflip", style=discord.ButtonStyle.secondary, emoji="🪙")
    async def coin(self, interaction: discord.Interaction, _): await self._call(interaction, ('coinflip','coinflip_cmd'))
    @discord.ui.button(label="Roleta", style=discord.ButtonStyle.secondary, emoji="🎡")
    async def roulette(self, interaction: discord.Interaction, _): await self._call(interaction, ('roulette','roulette_cmd'))
    @discord.ui.button(label="Crash", style=discord.ButtonStyle.secondary, emoji="📈")
    async def crash(self, interaction: discord.Interaction, _): await self._call(interaction, ('crash','crash_cmd'))
    @discord.ui.button(label="Blackjack", style=discord.ButtonStyle.secondary, emoji="🃏")
    async def bj(self, interaction: discord.Interaction, _): await self._call(interaction, ('blackjack','blackjack_cmd'))
    @discord.ui.button(label="Mines", style=discord.ButtonStyle.secondary, emoji="💣")
    async def mines(self, interaction: discord.Interaction, _): await self._call(interaction, ('mines','mines_cmd'))


class DropdownHubView(discord.ui.View):
    def __init__(self, cog, guild, user_id):
        super().__init__(timeout=300); self.cog=cog; self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Painel", style=discord.ButtonStyle.primary, emoji="📂", row=0)
    async def open_panel(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'open_painel'):
            await self.cog.open_painel(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)
    @discord.ui.button(label="Criar menu", style=discord.ButtonStyle.success, emoji="➕", row=0)
    async def create_menu(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'open_create'):
            await self.cog.open_create(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)
    @discord.ui.button(label="Listar", style=discord.ButtonStyle.secondary, emoji="📋", row=0)
    async def list_menus(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'send_list'):
            await self.cog.send_list(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)
    @discord.ui.button(label="Info", style=discord.ButtonStyle.secondary, emoji="ℹ️", row=1)
    async def info_menu(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'prompt_info'):
            await self.cog.prompt_info(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)
    @discord.ui.button(label="Adicionar opcao", style=discord.ButtonStyle.secondary, emoji="🧩", row=1)
    async def add_option(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'prompt_add_option'):
            await self.cog.prompt_add_option(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)
    @discord.ui.button(label="Publicar", style=discord.ButtonStyle.secondary, emoji="📣", row=1)
    async def publish_menu(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'prompt_publish'):
            await self.cog.prompt_publish(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)
    @discord.ui.button(label="Excluir", style=discord.ButtonStyle.danger, emoji="🗑️", row=1)
    async def delete_menu(self, interaction: discord.Interaction, _):
        if hasattr(self.cog, 'prompt_delete'):
            await self.cog.prompt_delete(interaction)
        else:
            await interaction.response.send_message("Modulo de dropdown indisponivel.", ephemeral=True)


class GamesHubView(discord.ui.View):
    def __init__(self, cog, guild, user_id):
        super().__init__(timeout=300); self.cog=cog; self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Perfil", style=discord.ButtonStyle.primary, emoji="👤")
    async def profile(self, interaction: discord.Interaction, _):
        for n in ('profile','profile_cmd'): 
            fn=getattr(self.cog,n,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Perfil indisponivel.", ephemeral=True)
    @discord.ui.button(label="Missoes", style=discord.ButtonStyle.secondary, emoji="🎯")
    async def missions(self, interaction: discord.Interaction, _):
        for n in ('missions','missions_cmd'):
            fn=getattr(self.cog,n,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Missoes indisponivel.", ephemeral=True)
    @discord.ui.button(label="Ranking", style=discord.ButtonStyle.secondary, emoji="🏆")
    async def ranking(self, interaction: discord.Interaction, _):
        for n in ('ranking','leaderboard'):
            fn=getattr(self.cog,n,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Ranking indisponivel.", ephemeral=True)


class InvitesHubView(discord.ui.View):
    def __init__(self, cog, guild, user_id):
        super().__init__(timeout=300); self.cog=cog; self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Meus convites", style=discord.ButtonStyle.primary, emoji="📨")
    async def myinv(self, interaction: discord.Interaction, _):
        for n in ('invites','invites_cmd'):
            fn=getattr(self.cog,n,None)
            if fn:
                try: await fn(interaction, interaction.user); return
                except TypeError:
                    try: await fn(interaction); return
                    except Exception: pass
        await interaction.response.send_message("Indisponivel.", ephemeral=True)
    @discord.ui.button(label="Ranking convites", style=discord.ButtonStyle.secondary, emoji="🏅")
    async def rank(self, interaction: discord.Interaction, _):
        for n in ('inviterank','invite_rank'):
            fn=getattr(self.cog,n,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Indisponivel.", ephemeral=True)


class ModHubView(discord.ui.View):
    def __init__(self, guild, user_id):
        super().__init__(timeout=300); self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Painel Mod", style=discord.ButtonStyle.danger, emoji="🛡️")
    async def panel(self, interaction: discord.Interaction, _):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Sem permissao.", ephemeral=True); return
        await _dd_modpanel(interaction)
    @discord.ui.button(label="Lock canal", style=discord.ButtonStyle.secondary, emoji="🔒")
    async def lock(self, interaction: discord.Interaction, _): await _dd_lock(interaction)
    @discord.ui.button(label="Unlock canal", style=discord.ButtonStyle.secondary, emoji="🔓")
    async def unlock(self, interaction: discord.Interaction, _): await _dd_unlock(interaction)
    @discord.ui.button(label="Modlog", style=discord.ButtonStyle.secondary, emoji="📜")
    async def modlog(self, interaction: discord.Interaction, _): await _dd_modlog(interaction, 10)


class UtilHubView(discord.ui.View):
    def __init__(self, guild, user_id):
        super().__init__(timeout=300); self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Server info", style=discord.ButtonStyle.secondary, emoji="🏠")
    async def sinfo(self, interaction: discord.Interaction, _): await _dd_serverinfo(interaction)
    @discord.ui.button(label="Avatar", style=discord.ButtonStyle.secondary, emoji="🖼️")
    async def av(self, interaction: discord.Interaction, _): await _dd_avatar(interaction, interaction.user)
    @discord.ui.button(label="Roles", style=discord.ButtonStyle.secondary, emoji="🏷️")
    async def roles(self, interaction: discord.Interaction, _): await _dd_roles(interaction)
    @discord.ui.button(label="Canais", style=discord.ButtonStyle.secondary, emoji="📁")
    async def channels(self, interaction: discord.Interaction, _): await _dd_channels(interaction)
    @discord.ui.button(label="Members", style=discord.ButtonStyle.secondary, emoji="👥")
    async def members(self, interaction: discord.Interaction, _): await _dd_members(interaction)


class MemoryHubView(discord.ui.View):
    def __init__(self, guild, user_id):
        super().__init__(timeout=300); self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Ver minha memoria", style=discord.ButtonStyle.primary, emoji="🧠")
    async def viewmem(self, interaction: discord.Interaction, _):
        cog = interaction.client.get_cog("UserMemory")
        if not cog:
            await interaction.response.send_message("Modulo de memoria nao carregado.", ephemeral=True); return
        # try common methods
        for n in ('memory_view','list_memory','view'):
            fn=getattr(cog,n,None)
            if fn:
                try: await fn(interaction); return
                except TypeError:
                    try: await fn(interaction, interaction.user); return
                    except Exception: pass
        await interaction.response.send_message("Use o painel de memoria (indisponivel via atalho).", ephemeral=True)
    @discord.ui.button(label="Limpar memoria", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def clearmem(self, interaction: discord.Interaction, _):
        cog = interaction.client.get_cog("UserMemory")
        if not cog:
            await interaction.response.send_message("Modulo de memoria nao carregado.", ephemeral=True); return
        for n in ('memory_clear','clear_memory'):
            fn=getattr(cog,n,None)
            if fn:
                try: await fn(interaction); return
                except Exception: pass
        await interaction.response.send_message("Indisponivel.", ephemeral=True)


class AdminHubView(discord.ui.View):
    def __init__(self, guild, user_id):
        super().__init__(timeout=300); self.guild=guild; self.user_id=user_id
    async def interaction_check(self, interaction):
        if interaction.user.id!=self.user_id: await interaction.response.send_message("Abra seu proprio painel.", ephemeral=True); return False
        return True
    @discord.ui.button(label="Sync comandos", style=discord.ButtonStyle.primary, emoji="🔄")
    async def sync(self, interaction: discord.Interaction, _): await _dd_sync(interaction)
    @discord.ui.button(label="Comandos custom", style=discord.ButtonStyle.secondary, emoji="🧩")
    async def customs(self, interaction: discord.Interaction, _): await _dd_commands(interaction)
    @discord.ui.button(label="Todos comandos", style=discord.ButtonStyle.secondary, emoji="📋")
    async def allcmds(self, interaction: discord.Interaction, _): await _dd_allcommands(interaction)
    @discord.ui.button(label="Mod panel", style=discord.ButtonStyle.secondary, emoji="🛡️")
    async def modp(self, interaction: discord.Interaction, _): await _dd_modpanel(interaction)


@bot.tree.command(name="dropdashbord", description="Central King XF: acesse todos os comandos em um so lugar.")
@app_commands.describe(
    categoria="Abrir direto em uma categoria (opcional)",
    acao="Acao rapida (opcional)",
    texto="Texto/argumento (para poll, request, etc.)",
    usuario="Usuario alvo (quando aplicavel)",
    quantidade="Quantidade (quando aplicavel)",
)
@app_commands.choices(categoria=[
    app_commands.Choice(name="Economia", value="economia"),
    app_commands.Choice(name="Cassino/Jogos", value="casino"),
    app_commands.Choice(name="Sorteios", value="sorteio"),
    app_commands.Choice(name="Tickets", value="tickets"),
    app_commands.Choice(name="Dropdown Menus", value="dropdown"),
    app_commands.Choice(name="Embed Editor", value="embed"),
    app_commands.Choice(name="Boas-vindas", value="welcome"),
    app_commands.Choice(name="Gamificacao", value="games"),
    app_commands.Choice(name="Convites", value="invites"),
    app_commands.Choice(name="Moderacao/Logs", value="moderacao"),
    app_commands.Choice(name="Ferramentas/Util", value="util"),
    app_commands.Choice(name="IA & Memoria", value="ia"),
    app_commands.Choice(name="Admin", value="admin"),
])
@app_commands.choices(acao=[
    app_commands.Choice(name="abrir painel", value="painel"),
    app_commands.Choice(name="sync (admin)", value="sync"),
    app_commands.Choice(name="poll (util)", value="poll"),
    app_commands.Choice(name="serverinfo", value="serverinfo"),
    app_commands.Choice(name="userinfo", value="userinfo"),
    app_commands.Choice(name="avatar", value="avatar"),
    app_commands.Choice(name="roles", value="roles"),
    app_commands.Choice(name="channels", value="channels"),
    app_commands.Choice(name="members", value="members"),
    app_commands.Choice(name="lock", value="lock"),
    app_commands.Choice(name="unlock", value="unlock"),
    app_commands.Choice(name="modlog", value="modlog"),
    app_commands.Choice(name="commands", value="commands"),
    app_commands.Choice(name="allcommands", value="allcommands"),
    app_commands.Choice(name="modpanel", value="modpanel"),
    app_commands.Choice(name="request", value="request"),
])
async def dropdashbord(
    interaction: discord.Interaction,
    categoria: app_commands.Choice[str] | None = None,
    acao: app_commands.Choice[str] | None = None,
    texto: str | None = None,
    usuario: discord.Member | None = None,
    quantidade: int | None = None,
) -> None:
    # quick actions
    action = acao.value if acao else None
    if action == "sync":
        await _dd_sync(interaction); return
    if action == "poll":
        # texto format: "Pergunta | opcao1 | opcao2"
        if not texto or "|" not in texto:
            await interaction.response.send_message("Para poll, informe em `texto`: `Pergunta | opcao1 | opcao2`", ephemeral=True); return
        parts = [p.strip() for p in texto.split("|") if p.strip()]
        if len(parts) < 3:
            await interaction.response.send_message("Formato: `Pergunta | opcao1 | opcao2`", ephemeral=True); return
        await _dd_poll(interaction, parts[0], "|".join(parts[1:])); return
    if action == "serverinfo":
        await _dd_serverinfo(interaction); return
    if action == "userinfo":
        await _dd_userinfo(interaction, usuario); return
    if action == "avatar":
        await _dd_avatar(interaction, usuario); return
    if action == "roles":
        await _dd_roles(interaction); return
    if action == "channels":
        await _dd_channels(interaction); return
    if action == "members":
        await _dd_members(interaction); return
    if action == "lock":
        await _dd_lock(interaction); return
    if action == "unlock":
        await _dd_unlock(interaction); return
    if action == "modlog":
        await _dd_modlog(interaction, quantidade or 10); return
    if action == "commands":
        await _dd_commands(interaction); return
    if action == "allcommands":
        await _dd_allcommands(interaction); return
    if action == "modpanel":
        await _dd_modpanel(interaction); return
    if action == "request":
        if not texto:
            await interaction.response.send_message("Informe o pedido no campo `texto`.", ephemeral=True); return
        await _dd_request(interaction, texto); return

    # category direct open: simulate select
    if categoria and categoria.value:
        # build a fake interaction flow by sending panel pre-opened? easiest: open central and instruct,
        # but better: handle category directly.
        # We'll reuse the select callback logic by instantiating a selector and calling its handler via a small helper.
        view = DropCentralView(interaction.guild, interaction.user.id)
        embed = _central_embed(interaction.guild)
        # pre-select: just show the category hub directly by constructing a synthetic call
        sel = DropCategorySelect(interaction.guild, interaction.user.id)
        # monkey: set values
        sel._selected_values = [categoria.value]  # type: ignore
        # Instead of faking, just send central view and also show hint
        embed.description = (embed.description or "") + f"\n\n➡️ Categoria selecionada: **{categoria.name}** — escolha no menu abaixo."
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        return

    # default: open central panel
    await interaction.response.send_message(embed=_central_embed(interaction.guild), view=DropCentralView(interaction.guild, interaction.user.id), ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit(
            "Bot token not configured. Copy .env.example to .env and set DISCORD_TOKEN."
        )
    bot.run(TOKEN)
