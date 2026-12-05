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
            "giveaway_system",
            "invite_tracker",
            "welcome_system",
            "embed_editor",
            "gamification_system",
            "economy_system",
            "sorteio_system",
            "server_tools",
            "preventive_moderation",
            "ai_tools",
            "user_memory",
            "python_academy",
        ):
            try:
                await self.load_extension(extension)
            except Exception as exc:
                print(f"Failed to load {extension}: {type(exc).__name__}: {exc}")

        await self.sync_commands()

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


@bot.tree.command(name="sync", description="Sincronizar os comandos com o Discord.")
@app_commands.checks.has_permissions(administrator=True)
async def sync_commands(interaction: discord.Interaction) -> None:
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


@bot.tree.command(name="poll", description="Create a poll with reaction voting.")
@app_commands.describe(
    title="The poll question",
    options="Enter 2 to 10 options separated by |",
)
async def poll(interaction: discord.Interaction, title: str, options: str) -> None:
    choices = [item.strip() for item in options.split("|") if item.strip()]

    if not 2 <= len(choices) <= 10:
        await interaction.response.send_message(
            "Please provide 2 to 10 options, separated by the | symbol.",
            ephemeral=True,
        )
        return

    if len(title) > 250 or any(len(item) > 100 for item in choices):
        await interaction.response.send_message(
            "The title can be up to 250 characters and each option up to 100.",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title=title,
        description="Vote by reacting below:",
        color=discord.Color.blurple(),
    )
    for emoji, choice in zip(VOTE_EMOJIS, choices):
        embed.add_field(name=emoji, value=choice, inline=False)

    await interaction.response.send_message(embed=embed)
    message = await interaction.original_response()

    try:
        for emoji in VOTE_EMOJIS[:len(choices)]:
            await message.add_reaction(emoji)
    except discord.Forbidden:
        await interaction.followup.send(
            "The poll was created, but I need the Add Reactions permission.",
            ephemeral=True,
        )


@bot.tree.command(name="request", description="Send a request to the server staff.")
@app_commands.describe(text="Describe what you are requesting.")
async def request(interaction: discord.Interaction, text: str) -> None:
    if interaction.guild is None:
        await interaction.response.send_message(
            "Please use this command inside the server.", ephemeral=True
        )
        return

    if not STAFF_CHANNEL_ID:
        await interaction.response.send_message(
            "The staff channel has not been configured yet.", ephemeral=True
        )
        return

    text = text.strip()
    if not text or len(text) > 1000:
        await interaction.response.send_message(
            "Please enter a request with up to 1,000 characters.", ephemeral=True
        )
        return

    channel = bot.get_channel(STAFF_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(STAFF_CHANNEL_ID)
        except discord.HTTPException:
            channel = None

    if channel is None or getattr(channel, "guild", None) is None:
        await interaction.response.send_message(
            "I could not find the staff channel. Please check its configured ID.",
            ephemeral=True,
        )
        return

    if channel.guild.id != interaction.guild.id:
        await interaction.response.send_message(
            "The configured staff channel does not belong to this server.",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="New Member Request",
        description=text,
        color=discord.Color.gold(),
    )
    embed.add_field(name="Submitted by", value=interaction.user.display_name)
    embed.add_field(name="Server", value=interaction.guild.name)

    try:
        await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        await interaction.response.send_message(
            "I do not have permission to post in the staff channel.",
            ephemeral=True,
        )
        return
    except discord.HTTPException:
        await interaction.response.send_message(
            "Discord could not accept the request right now. Please try again later.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        "Your request has been sent to the staff team.", ephemeral=True
    )


@bot.tree.command(
    name="setcommand",
    description="Create or update a custom King XF command.",
)
@app_commands.describe(
    name="Short command name, such as rules or schedule",
    response="The message King XF will send",
)
async def set_command(
    interaction: discord.Interaction,
    name: str,
    response: str,
) -> None:
    if (
        interaction.guild is None
        or not isinstance(interaction.user, discord.Member)
        or not interaction.user.guild_permissions.manage_guild
    ):
        await interaction.response.send_message(
            "Only server managers can create custom commands.",
            ephemeral=True,
        )
        return

    name = name.lower().strip()
    response = response.strip()

    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name):
        await interaction.response.send_message(
            "Use 1 to 32 lowercase letters, numbers, hyphens, or underscores.",
            ephemeral=True,
        )
        return

    if not response or len(response) > 1500:
        await interaction.response.send_message(
            "The response must be between 1 and 1,500 characters.",
            ephemeral=True,
        )
        return

    custom_commands = load_custom_commands()
    custom_commands[name] = response
    save_custom_commands(custom_commands)

    await interaction.response.send_message(
        f"Command `/{name}` saved. Use `/custom name:{name}` to run it.",
        ephemeral=True,
    )


@bot.tree.command(name="custom", description="Show a saved custom command.")
@app_commands.describe(name="The name of the saved command")
async def custom(interaction: discord.Interaction, name: str) -> None:
    response = load_custom_commands().get(name.lower().strip())

    if response is None:
        await interaction.response.send_message(
            "I could not find that custom command.", ephemeral=True
        )
        return

    await interaction.response.send_message(
        response,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="commands", description="List the custom commands.")
async def list_custom_commands(interaction: discord.Interaction) -> None:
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


@bot.tree.command(name="allcommands", description="List every slash command registered in King XF.")
async def list_all_commands(interaction: discord.Interaction) -> None:
    groups: dict[str, list[str]] = {}
    for command in sorted(bot.tree.get_commands(), key=lambda item: item.name):
        binding = getattr(command, "binding", None)
        group_name = getattr(binding, "qualified_name", None)
        if not group_name:
            group_name = getattr(binding, "name", None) or getattr(binding, "__class__", type("X", (), {})).__name__
        if group_name in {"KingXF", "Bot"}:
            group_name = "Geral"
        groups.setdefault(str(group_name), []).append(f"`/{command.name}`")

    embed = discord.Embed(title="Comandos do King XF", color=discord.Color.blurple())
    total = sum(len(items) for items in groups.values())
    embed.description = f"{total} comandos registrados."
    for group_name in sorted(groups):
        embed.add_field(
            name=group_name,
            value=" ".join(groups[group_name]),
            inline=False,
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)


def make_dashboard_embed(guild: discord.Guild | None) -> discord.Embed:
    embed = discord.Embed(
        title="Painel do King XF",
        description="Quick control panel for your server.",
        color=discord.Color.blurple(),
        timestamp=discord.utils.utcnow(),
    )

    embed.add_field(
        name="Comandos da comunidade",
        value=(
            "`/poll` — criar uma enquete\n"
            "`/request` — enviar uma solicitação à equipe\n"
            "`/custom` — usar uma resposta personalizada salva\n"
            "`/commands` — listar respostas personalizadas"
        ),
        inline=False,
    )
    embed.add_field(
        name="Comando da equipe",
        value="`/setcommand` — criar ou atualizar uma resposta personalizada (somente gerentes)",
        inline=False,
    )
    embed.add_field(
        name="Moderação",
        value="`/modpanel` — abrir o painel de moderação",
        inline=False,
    )
    embed.add_field(
        name="Tickets e sorteios",
        value=(
            "`/ticketdashboard` — configurar categorias, cargos de suporte, registros e painéis\n"
            "`/giveawaydashboard` — iniciar, consultar, encerrar ou sortear novos vencedores"
        ),
        inline=False,
    )
    embed.add_field(
        name="Convites",
        value="/invites — consultar convites\n/inviterank — ver o ranking\n/invitedashboard — configurar registros",
        inline=False,
    )
    embed.add_field(
        name="Comunidade e utilidades",
        value=(
            "`/welcomedashboard` — configurar boas-vindas\n"
            "`/embededitor` — criar e publicar embeds\n"
            "`/memberinfo`, `/roleinfo`, `/serverinfo`, `/avatar` — consultar servidor e membros"
        ),
        inline=False,
    )
    embed.add_field(
        name="Gamificação",
        value=(
            "`/gamdashboard` — configurar XP e cargos por nível\n"
            "`/missions`, `/ranking`, `/ship`, `/profile`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Economia",
        value=(
            "`/ecodashboard` — configure ganhos, chances e loja\n"
            "`/work`, `/mine`, `/fish`, `/daily` — ganhe moedas\n"
            "`/wallet`, `/ecoranking`, `/inventory`, `/shop`, `/buy`\n"
            "`/pay` — transfer coins between members\n"
            "`/loan`, `/repay`, `/bank` — bank loans\n"
            "`/casino dice` — roll two dice and bet on the total"
        ),
        inline=False,
    )
    embed.add_field(
        name="Moderação preventiva",
        value=(
            "`/preventpanel` — painel completo de prevenção\n"
            "`/modstats`, `/modcases`, `/modlock`, `/modunlock`"
        ),
        inline=False,
    )
    embed.add_field(
        name="IA (requer chave NVIDIA)",
        value=(
            "`/askai`, `/summarize`, `/serverplan`, `/transcribe`\n"
            "`/aimemory`, `/airemember`, `/aiforget`, `/aifacts`, `/aistats`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Python Academy",
        value="`/pythonacademy` — criar uma academia completa de Python em inglês (somente gerentes)",
        inline=False,
    )
    if guild is not None:
        embed.add_field(name="Servidor", value=guild.name, inline=True)
        embed.add_field(name="Membros", value=str(guild.member_count or "Desconhecido"), inline=True)

    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
        embed.set_footer(text=f"King XF • latência {round(bot.latency * 1000)} ms")

    embed.set_footer(text="King XF • painel renovado")
    embed.timestamp = discord.utils.utcnow()
    return embed


class DashboardView(discord.ui.View):
    def __init__(self, guild_id: int | None) -> None:
        super().__init__(timeout=300)
        add_language_button(self, guild_id)

    @discord.ui.button(label="Atualizar", emoji="🔄", style=discord.ButtonStyle.primary)
    async def refresh_dashboard(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.edit_message(
            embed=make_dashboard_embed(interaction.guild),
            view=self,
        )

    @discord.ui.button(label="Guia de comandos", emoji="📖", style=discord.ButtonStyle.secondary)
    async def command_guide(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_message(
            "**Guia rápido**\n"
            "• `/poll` — informe uma pergunta e separe as opções com `|`.\n"
            "• `/request` — envie uma mensagem ao canal configurado da equipe.\n"
            "• `/setcommand` — salve uma resposta personalizada (somente gerentes).\n"
            "• `/custom` — exiba uma resposta salva.\n"
            "• `/commands` — liste as respostas salvas.\n"
            "• `/allcommands` — liste todos os comandos do bot.\n"
            "• `/modpanel` — abra o painel de moderação (somente moderadores).\n"
            "• `/ticketdashboard` — configure e gerencie tickets (somente gerentes).\n"
            "• `/giveawaydashboard` — gerencie sorteios (somente gerentes).\n"
            "• `/invites` — veja quem convidou membros.\n"
            "• `/inviterank` — consulte o ranking de convites.\n"
            "• `/invitedashboard` — configure o canal de registros (somente gerentes).\n"
            "• `/welcomedashboard` — configure mensagens de boas-vindas.\n"
            "• `/embededitor` — crie e publique embeds revisados.\n"
            "• `/gamdashboard` — configure XP e cargos por nível; `/missions`, `/ranking`, `/ship` e `/profile` são comandos de membros.\n"
            "• `/ecodashboard` — configure mínimos, cooldowns, chances, nome/emoji da moeda, dados e loja; `/work`, `/mine`, `/fish`, `/daily`, `/wallet`, `/ecoranking`, `/inventory`, `/shop` e `/buy` são comandos de membros.\n"
            "• `/pay` — transfer coins to another member.\n"
            "• `/loan`, `/repay` and `/bank` — borrow from the bank, pay back debt and see rules; debt can make net balance negative.\n"
            "• `/casino dice` — roll two dice and bet on below 7, exactly 7, or above 7.\n"
            "• `/preventpanel` — configure spam, raid, links, palavras e lockdown; `/modstats`, `/modcases`, `/modlock` e `/modunlock` dão o resto.\n"
            "• `/memberinfo`, `/roleinfo`, `/serverinfo` e `/avatar` — consulte informações do servidor.\n"
            "• `/askai` e `/summarize` usam a chave NVIDIA configurada no arquivo `.env`; `/aimemory`, `/airemember` e `/aifacts` controlam contexto e fatos.\n"
            "• `/serverplan` monta uma prévia de cargos e canais; só cria a estrutura após a confirmação.\n"
            "• `/transcribe` transcreve anexos de áudio com NVIDIA Riva.\n"

            "• `/store` — abra a loja com carrinho privado.\n"
            "• `/pythonacademy` — crie ou repare a categoria de aulas completas de Python (somente gerentes).",
            ephemeral=True,
        )


MODERATION_PERMISSIONS = {
    "timeout": "moderate_members",
    "kick": "kick_members",
    "ban": "ban_members",
    "unban": "ban_members",
    "warn": "manage_messages",
}


class MemberActionModal(discord.ui.Modal):
    def __init__(self, action: str) -> None:
        titles = {
            "timeout": "Silenciar membro",
            "kick": "Expulsar membro",
            "ban": "Banir membro",
            "unban": "Revogar banimento",
            "warn": "Advertir membro",
        }
        super().__init__(title=titles[action], timeout=300)
        self.action = action
        target_label = "ID do usuário banido" if action == "unban" else "ID ou menção do membro"
        self.target_input = discord.ui.TextInput(
            label=target_label,
            placeholder="Cole um ID do Discord ou mencione o usuário",
            max_length=40,
        )
        self.reason_input = discord.ui.TextInput(
            label="Motivo",
            placeholder="Informe o motivo da ação de moderação",
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=300,
        )
        self.add_item(self.target_input)
        if action == "timeout":
            self.duration_input = discord.ui.TextInput(
                label="Duração em minutos (1–40320)",
                placeholder="Por exemplo: 60",
                max_length=5,
            )
            self.add_item(self.duration_input)
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        permission = MODERATION_PERMISSIONS[self.action]
        if guild is None or not interaction_has_permission(interaction, permission):
            await interaction.response.send_message(
                "You do not have permission to perform this moderation action.",
                ephemeral=True,
            )
            return

        target_id = parse_discord_id(self.target_input.value)
        if target_id is None:
            await interaction.response.send_message(
                "Enter a numeric Discord user ID or a valid user mention.",
                ephemeral=True,
            )
            return

        reason = self.reason_input.value.strip()
        actor = interaction.user

        if self.action == "unban":
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                ban_entry = await guild.fetch_ban(discord.Object(id=target_id))
                await guild.unban(ban_entry.user, reason=reason)
            except discord.NotFound:
                await interaction.followup.send(
                    "That user is not currently banned from this server.",
                    ephemeral=True,
                )
                return
            except discord.Forbidden:
                await interaction.followup.send(
                    "I do not have permission to unban that user.", ephemeral=True
                )
                return
            except discord.HTTPException:
                await interaction.followup.send(
                    "Discord could not complete the unban. Please try again.",
                    ephemeral=True,
                )
                return

            await send_moderation_log(
                guild, "Unban", actor, f"User ID {target_id}", reason
            )
            await interaction.followup.send(
                f"User `{target_id}` has been unbanned.", ephemeral=True
            )
            return

        try:
            target = guild.get_member(target_id) or await guild.fetch_member(target_id)
        except discord.NotFound:
            await interaction.response.send_message(
                "I could not find that member in this server.", ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "I could not look up that member. Please try again.", ephemeral=True
            )
            return

        if target.id == actor.id:
            await interaction.response.send_message(
                "You cannot use this action on yourself.", ephemeral=True
            )
            return
        if target.id == guild.owner_id:
            await interaction.response.send_message(
                "The server owner cannot be moderated by this panel.", ephemeral=True
            )
            return
        protected_roles = [
            role for role in target.roles
            if role.id in PROTECTED_MODERATION_ROLE_IDS
        ]
        if self.action in {"timeout", "kick", "ban"} and protected_roles:
            await interaction.response.send_message(
                "This member has a protected role and cannot be timed out, kicked, or banned by King XF.",
                ephemeral=True,
            )
            return
        if (
            actor.id != guild.owner_id
            and target.top_role >= actor.top_role
        ):
            await interaction.response.send_message(
                "You cannot moderate a member with an equal or higher role.",
                ephemeral=True,
            )
            return

        if self.action != "warn":
            bot_member = guild.me
            if bot_member is None or target.top_role >= bot_member.top_role:
                await interaction.response.send_message(
                    "Move the King XF role above the target member's highest role, then try again.",
                    ephemeral=True,
                )
                return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if self.action == "timeout":
                raw_duration = self.duration_input.value.strip()
                if not raw_duration.isdigit() or not 1 <= int(raw_duration) <= 40320:
                    await interaction.followup.send(
                        "Enter a timeout between 1 and 40,320 minutes (28 days).",
                        ephemeral=True,
                    )
                    return
                duration = int(raw_duration)
                await target.timeout(
                    timedelta(minutes=duration),
                    reason=reason,
                )
                action_label = "Timeout"
                details = f"Duration: {duration} minutes"
            elif self.action == "kick":
                await target.kick(reason=reason)
                action_label = "Kick"
                details = ""
            elif self.action == "ban":
                await target.ban(reason=reason)
                action_label = "Ban"
                details = "Message history was not deleted."
            else:
                warning_data = load_json_store(WARNINGS_FILE)
                guild_warnings = warning_data.setdefault(str(guild.id), {})
                member_warnings = guild_warnings.setdefault(str(target.id), [])
                member_warnings.append({
                    "reason": reason,
                    "moderator_id": actor.id,
                    "created_at": int(discord.utils.utcnow().timestamp()),
                })
                save_json_store(WARNINGS_FILE, warning_data)
                action_label = "Warning"
                details = f"Warning count: {len(member_warnings)}"

        except discord.Forbidden:
            await interaction.followup.send(
                "Discord denied this action. Check the bot's permissions and role position.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.followup.send(
                "Discord could not complete this action. Please try again.",
                ephemeral=True,
            )
            return
        except OSError:
            await interaction.followup.send(
                "I could not save the moderation record to disk.", ephemeral=True
            )
            return

        await send_moderation_log(
            guild,
            action_label,
            actor,
            f"{target} (`{target.id}`)",
            reason,
            details,
        )
        confirmation = {
            "timeout": f"{target.mention} was timed out for {duration} minutes.",
            "kick": f"{target} was kicked from the server.",
            "ban": f"{target} was banned from the server.",
            "warn": f"A warning was recorded for {target}.",
        }[self.action]
        await interaction.followup.send(confirmation, ephemeral=True)


class PurgeModal(discord.ui.Modal, title="Excluir mensagens do canal"):
    amount = discord.ui.TextInput(
        label="Informe de 1 a 10.000 mensagens ou ALL",
        placeholder="Por exemplo: 250 ou ALL",
        max_length=10,
    )
    confirm_all = discord.ui.TextInput(
        label="Para ALL, digite DELETE ALL",
        placeholder="Deixe vazio para informar uma quantidade",
        required=False,
        max_length=20,
    )
    reason = discord.ui.TextInput(
        label="Motivo",
        placeholder="Observação opcional de moderação",
        required=False,
        max_length=250,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction_has_permission(interaction, "manage_messages"):
            await interaction.response.send_message(
                "You need Manage Messages to use this action.", ephemeral=True
            )
            return

        channel = interaction.channel
        guild = interaction.guild
        raw_amount = self.amount.value.strip().lower()
        delete_all = raw_amount == "all"

        if guild is None or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Use this action in a server text channel.", ephemeral=True
            )
            return

        if delete_all:
            if not interaction_has_permission(interaction, "manage_guild"):
                await interaction.response.send_message(
                    "Only server managers can delete the entire channel history.",
                    ephemeral=True,
                )
                return
            if self.confirm_all.value.strip().upper() != "DELETE ALL":
                await interaction.response.send_message(
                    "To delete the entire channel history, type DELETE ALL in the confirmation field.",
                    ephemeral=True,
                )
                return
            amount = None
        elif raw_amount.isdigit() and 1 <= int(raw_amount) <= 10000:
            amount = int(raw_amount)
        else:
            await interaction.response.send_message(
                "Enter a number from 1 to 10,000, or enter ALL.", ephemeral=True
            )
            return

        reason = self.reason.value.strip() or "No reason provided"
        audit_reason = f"{interaction.user} ({interaction.user.id}): {reason}"
        await interaction.response.defer(ephemeral=True, thinking=True)

        deleted_count = 0
        cutoff = interaction.created_at
        try:
            if delete_all:
                while True:
                    batch = await channel.purge(
                        limit=1000,
                        before=cutoff,
                        reason=audit_reason,
                    )
                    deleted_count += len(batch)
                    if not batch:
                        break
                    await interaction.edit_original_response(
                        content=f"Deleting channel history… {deleted_count} messages deleted so far."
                    )
            else:
                deleted = await channel.purge(
                    limit=amount,
                    before=cutoff,
                    reason=audit_reason,
                )
                deleted_count = len(deleted)
        except discord.Forbidden:
            await interaction.edit_original_response(
                content=(
                    f"Stopped after deleting {deleted_count} messages. I need Manage Messages "
                    "and Read Message History in this channel."
                )
            )
            return
        except discord.HTTPException:
            await interaction.edit_original_response(
                content=(
                    f"Stopped after deleting {deleted_count} messages. Discord could not "
                    "delete the next batch; check the bot's permissions and try again."
                )
            )
            return

        await send_moderation_log(
            guild,
            "Purge All" if delete_all else "Purge",
            interaction.user,
            f"{deleted_count} messages in {channel.mention}",
            reason,
            "Entire channel history was requested." if delete_all else "",
        )
        if delete_all:
            result = (
                f"Finished deleting channel history. Deleted {deleted_count} messages "
                "that existed before the command was run."
            )
        else:
            result = f"Deleted {deleted_count} messages in {channel.mention}."
        await interaction.edit_original_response(content=result)


class SlowmodeModal(discord.ui.Modal, title="Configurar modo lento do canal"):
    seconds = discord.ui.TextInput(
        label="Intervalo em segundos (0–21600; 0 desativa)",
        placeholder="Por exemplo: 10",
        max_length=5,
    )
    reason = discord.ui.TextInput(
        label="Motivo",
        placeholder="Observação opcional de moderação",
        required=False,
        max_length=250,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction_has_permission(interaction, "manage_channels"):
            await interaction.response.send_message(
                "You need Manage Channels to change slowmode.", ephemeral=True
            )
            return
        channel = interaction.channel
        guild = interaction.guild
        raw_seconds = self.seconds.value.strip()
        if (
            guild is None
            or not isinstance(channel, discord.TextChannel)
            or not raw_seconds.isdigit()
            or not 0 <= int(raw_seconds) <= 21600
        ):
            await interaction.response.send_message(
                "Use a text channel and enter a delay from 0 to 21,600 seconds.",
                ephemeral=True,
            )
            return

        delay = int(raw_seconds)
        reason = self.reason.value.strip() or "No reason provided"
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await channel.edit(
                slowmode_delay=delay,
                reason=f"{interaction.user} ({interaction.user.id}): {reason}",
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I need Manage Channels in this channel.", ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.followup.send(
                "Discord could not update slowmode. Please try again.", ephemeral=True
            )
            return

        await send_moderation_log(
            guild,
            "Slowmode",
            interaction.user,
            channel.mention,
            reason,
            f"Delay: {delay} seconds",
        )
        result = "off" if delay == 0 else f"{delay} seconds"
        await interaction.followup.send(
            f"Slowmode in {channel.mention} is now {result}.", ephemeral=True
        )


class WarningsModal(discord.ui.Modal, title="Consultar advertências do membro"):
    user_id = discord.ui.TextInput(
        label="ID ou menção do membro",
        placeholder="Cole um ID do Discord ou mencione o usuário",
        max_length=40,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not (
            interaction_has_permission(interaction, "manage_messages")
            or interaction_has_permission(interaction, "moderate_members")
        ):
            await interaction.response.send_message(
                "You need Manage Messages or Moderate Members to view warnings.",
                ephemeral=True,
            )
            return
        guild = interaction.guild
        target_id = parse_discord_id(self.user_id.value)
        if guild is None or target_id is None:
            await interaction.response.send_message(
                "Enter a numeric Discord user ID or valid mention.", ephemeral=True
            )
            return

        warning_data = load_json_store(WARNINGS_FILE)
        records = warning_data.get(str(guild.id), {}).get(str(target_id), [])
        if not records:
            await interaction.response.send_message(
                f"No warnings are saved for user `{target_id}`.", ephemeral=True
            )
            return

        lines = []
        for index, record in enumerate(records[-10:], start=max(1, len(records) - 9)):
            timestamp = int(record.get("created_at", 0))
            moderator_id = record.get("moderator_id", "unknown")
            reason = str(record.get("reason", "No reason provided"))[:250]
            lines.append(
                f"**{index}.** <t:{timestamp}:R> — {reason} (by `{moderator_id}`)"
            )
        embed = discord.Embed(
            title=f"Warnings for user {target_id}",
            description="\n".join(lines),
            color=discord.Color.orange(),
        )
        embed.set_footer(text=f"Showing the latest {min(len(records), 10)} of {len(records)} warnings")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class ClearWarningsModal(discord.ui.Modal, title="Limpar advertências do membro"):
    user_id = discord.ui.TextInput(
        label="ID do membro",
        placeholder="Cole o ID numérico do usuário no Discord",
        max_length=24,
    )
    confirmation = discord.ui.TextInput(
        label="Digite CLEAR para confirmar",
        placeholder="CLEAR",
        max_length=5,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction_has_permission(interaction, "manage_messages"):
            await interaction.response.send_message(
                "You need Manage Messages to clear warning records.", ephemeral=True
            )
            return
        guild = interaction.guild
        target_id = parse_discord_id(self.user_id.value)
        if (
            guild is None
            or target_id is None
            or self.confirmation.value.strip().upper() != "CLEAR"
        ):
            await interaction.response.send_message(
                "Enter a valid user ID and type CLEAR exactly to confirm.",
                ephemeral=True,
            )
            return

        warning_data = load_json_store(WARNINGS_FILE)
        guild_warnings = warning_data.get(str(guild.id), {})
        removed = guild_warnings.pop(str(target_id), [])
        if guild_warnings:
            warning_data[str(guild.id)] = guild_warnings
        else:
            warning_data.pop(str(guild.id), None)
        try:
            save_json_store(WARNINGS_FILE, warning_data)
        except OSError:
            await interaction.response.send_message(
                "I could not update the warning records on disk.", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        await send_moderation_log(
            guild,
            "Clear Warnings",
            interaction.user,
            f"User ID {target_id}",
            "Warning records cleared by moderator.",
            f"Records removed: {len(removed)}",
        )
        await interaction.followup.send(
            f"Cleared {len(removed)} warning records for user `{target_id}`.",
            ephemeral=True,
        )


async def toggle_channel_lock(
    interaction: discord.Interaction,
    lock: bool,
) -> None:
    if not interaction_has_permission(interaction, "manage_channels"):
        await interaction.response.send_message(
            "You need Manage Channels to lock or unlock a channel.", ephemeral=True
        )
        return

    channel = interaction.channel
    guild = interaction.guild
    if guild is None or not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            "Use this action in a server text channel.", ephemeral=True
        )
        return

    locks = load_json_store(CHANNEL_LOCKS_FILE)
    key = f"{guild.id}:{channel.id}"
    reason = f"{interaction.user} ({interaction.user.id}) used the moderation panel"

    if lock:
        record = locks.get(key)
        if record is None:
            record = {
                "previous_send_messages": channel.overwrites_for(
                    guild.default_role
                ).send_messages,
                "previous_role_send_messages": {},
                "previous_permissions_synced": channel.permissions_synced,
            }
        role_states = record.setdefault("previous_role_send_messages", {})
        exempt_roles = []
        missing_roles = []
        for role_id in LOCK_EXEMPT_ROLE_IDS:
            role = guild.get_role(role_id)
            if role is None:
                missing_roles.append(role_id)
                continue
            role_key = str(role_id)
            if role_key not in role_states:
                role_states[role_key] = channel.overwrites_for(role).send_messages
            exempt_roles.append(role)

        locks[key] = record
        try:
            save_json_store(CHANNEL_LOCKS_FILE, locks)
        except OSError:
            await interaction.response.send_message(
                "I could not save the channel's original permission state.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        failed_roles = []
        try:
            everyone_overwrite = channel.overwrites_for(guild.default_role)
            everyone_overwrite.send_messages = False
            await channel.set_permissions(
                guild.default_role,
                overwrite=everyone_overwrite,
                reason=reason,
            )
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "I could not update the @everyone permission. Check that King XF has Manage Channels.",
                ephemeral=True,
            )
            return

        for role in exempt_roles:
            try:
                role_overwrite = channel.overwrites_for(role)
                role_overwrite.send_messages = True
                await channel.set_permissions(
                    role,
                    overwrite=role_overwrite,
                    reason=reason,
                )
            except (discord.Forbidden, discord.HTTPException):
                failed_roles.append(role.name)

        if failed_roles:
            await interaction.followup.send(
                "The channel is locked for @everyone, but I could not allow these exempt roles: "
                + ", ".join(failed_roles)
                + ". Check Manage Channels and try Lock Channel again.",
                ephemeral=True,
            )
            return

        action = "Channel Lock"
        message = (
            f"🔒 {channel.mention} is locked for @everyone. "
            f"{len(exempt_roles)} configured exempt roles can still send messages."
        )
        if missing_roles:
            message += f" {len(missing_roles)} configured role IDs were not found in this server."
    else:
        record = locks.get(key)
        if record is None:
            await interaction.response.send_message(
                "King XF has no saved lock for this channel, so I left its permissions unchanged.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        failed_roles = []
        everyone_overwrite = channel.overwrites_for(guild.default_role)
        everyone_overwrite.send_messages = record.get("previous_send_messages")
        try:
            await channel.set_permissions(
                guild.default_role,
                overwrite=everyone_overwrite,
                reason=reason,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I need Manage Channels to change this channel's permissions.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.followup.send(
                "Discord could not unlock this channel. Please try again.",
                ephemeral=True,
            )
            return

        for role_key, previous_value in record.get(
            "previous_role_send_messages", {}
        ).items():
            try:
                role = guild.get_role(int(role_key))
            except (TypeError, ValueError):
                role = None
            if role is None:
                continue
            try:
                role_overwrite = channel.overwrites_for(role)
                role_overwrite.send_messages = previous_value
                await channel.set_permissions(
                    role,
                    overwrite=role_overwrite,
                    reason=reason,
                )
            except (discord.Forbidden, discord.HTTPException):
                failed_roles.append(role.name)

        if failed_roles:
            await interaction.followup.send(
                "The @everyone permission was restored, but I could not restore these role permissions: "
                + ", ".join(failed_roles)
                + ". The lock record was kept; fix the permissions and use Unlock Channel again.",
                ephemeral=True,
            )
            return

        if record.get("previous_permissions_synced") and channel.category is not None:
            try:
                await channel.edit(sync_permissions=True, reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                await interaction.followup.send(
                    "I restored the send permissions, but could not re-sync this channel with its category. The lock record was kept; use Unlock Channel again after checking Manage Channels.",
                    ephemeral=True,
                )
                return

        locks.pop(key, None)
        try:
            save_json_store(CHANNEL_LOCKS_FILE, locks)
        except OSError:
            await interaction.followup.send(
                "The channel was unlocked, but I could not update the saved lock record.",
                ephemeral=True,
            )
            return
        action = "Channel Unlock"
        message = f"🔓 {channel.mention} has been unlocked and the saved permissions were restored."

    await send_moderation_log(guild, action, interaction.user, channel.mention, reason)
    await interaction.followup.send(message, ephemeral=True)


async def open_member_action(
    interaction: discord.Interaction,
    action: str,
) -> None:
    permission = MODERATION_PERMISSIONS[action]
    if not interaction_has_permission(interaction, permission):
        pretty_permission = permission.replace("_", " ").title()
        await interaction.response.send_message(
            f"You need {pretty_permission} to use this action.", ephemeral=True
        )
        return
    await interaction.response.send_modal(MemberActionModal(action))


class ModerationPanelView(discord.ui.View):
    def __init__(self, guild_id: int) -> None:
        super().__init__(timeout=600)
        add_language_button(self, guild_id)

    @discord.ui.button(label="Silenciar", emoji="⏳", style=discord.ButtonStyle.secondary, row=0)
    async def timeout_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_member_action(interaction, "timeout")

    @discord.ui.button(label="Expulsar", emoji="👢", style=discord.ButtonStyle.danger, row=0)
    async def kick_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_member_action(interaction, "kick")

    @discord.ui.button(label="Banir", emoji="🔨", style=discord.ButtonStyle.danger, row=0)
    async def ban_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_member_action(interaction, "ban")

    @discord.ui.button(label="Revogar ban", emoji="↩️", style=discord.ButtonStyle.secondary, row=0)
    async def unban_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_member_action(interaction, "unban")

    @discord.ui.button(label="Advertir", emoji="⚠️", style=discord.ButtonStyle.secondary, row=0)
    async def warn_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await open_member_action(interaction, "warn")

    @discord.ui.button(label="Apagar mensagens", emoji="🧹", style=discord.ButtonStyle.secondary, row=1)
    async def purge_messages(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction_has_permission(interaction, "manage_messages"):
            await interaction.response.send_message(
                "You need Manage Messages to purge messages.", ephemeral=True
            )
            return
        await interaction.response.send_modal(PurgeModal())

    @discord.ui.button(label="Modo lento", emoji="🐢", style=discord.ButtonStyle.secondary, row=1)
    async def set_slowmode(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction_has_permission(interaction, "manage_channels"):
            await interaction.response.send_message(
                "You need Manage Channels to change slowmode.", ephemeral=True
            )
            return
        await interaction.response.send_modal(SlowmodeModal())

    @discord.ui.button(label="Trancar canal", emoji="🔒", style=discord.ButtonStyle.danger, row=1)
    async def lock_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await toggle_channel_lock(interaction, True)

    @discord.ui.button(label="Destrancar canal", emoji="🔓", style=discord.ButtonStyle.success, row=1)
    async def unlock_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await toggle_channel_lock(interaction, False)

    @discord.ui.button(label="Ver advertências", emoji="📋", style=discord.ButtonStyle.secondary, row=1)
    async def view_warnings(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not (
            interaction_has_permission(interaction, "manage_messages")
            or interaction_has_permission(interaction, "moderate_members")
        ):
            await interaction.response.send_message(
                "You need Manage Messages or Moderate Members to view warnings.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(WarningsModal())

    @discord.ui.button(label="Limpar advertências", emoji="🗑️", style=discord.ButtonStyle.danger, row=2)
    async def clear_warnings(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction_has_permission(interaction, "manage_messages"):
            await interaction.response.send_message(
                "You need Manage Messages to clear warning records.", ephemeral=True
            )
            return
        await interaction.response.send_modal(ClearWarningsModal())


@bot.tree.command(name="modpanel", description="Open the King XF moderation panel.")
async def moderation_panel(interaction: discord.Interaction) -> None:
    if interaction.guild is None or not can_open_moderation_panel(interaction):
        await interaction.response.send_message(
            "This panel is available to server moderators only.", ephemeral=True
        )
        return

    embed = discord.Embed(
        title="Painel de Moderação do King XF",
        description=(
            "Escolha uma ação abaixo. Cada ação verifica suas permissões no Discord e a hierarquia de cargos.\n\n"
            "**Ações de membros:** silenciar, expulsar, banir, revogar banimento, advertir, consultar ou limpar advertências.\n"
            "**Ações de canal:** apagar mensagens recentes, configurar modo lento e trancar ou destrancar este canal."
        ),
        color=discord.Color.red(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name="Importante",
        value=(
            "A exclusão pode apagar até 10.000 mensagens ou todo o histórico após a confirmação de um gerente. "
            "Trancar altera a permissão de envio de mensagens do `@everyone` e pode ser revertido com Destrancar. "
            "O silenciamento pode durar até 28 dias."
        ),
        inline=False,
    )
    embed.set_footer(text="Cada ação exige a permissão correspondente no Discord.")
    await interaction.response.send_message(
        embed=embed,
        view=ModerationPanelView(interaction.guild_id),
        ephemeral=True,
    )


@bot.tree.command(name="dashboard", description="Open the King XF server panel.")
async def dashboard(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        embed=make_dashboard_embed(interaction.guild),
        view=DashboardView(interaction.guild_id),
    )


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit(
            "Bot token not configured. Copy .env.example to .env and set DISCORD_TOKEN."
        )
    bot.run(TOKEN)
