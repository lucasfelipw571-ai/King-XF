"""Moderação preventiva do King XF: spam, raid, links, menções e lockdown."""

import asyncio
import json
import re
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button, is_server_manager


DATA_FILE = Path(__file__).resolve().parent / "preventive_moderation_data.json"
MAX_CASES = 200
URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+)", re.IGNORECASE)
TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

ACTION_LABELS = {
    "spam": "Spam",
    "raid": "Raid",
    "mention": "Menções em massa",
    "link": "Link bloqueado",
    "word": "Palavra bloqueada",
    "lockdown": "Lockdown manual",
    "unlock": "Reabertura manual",
}


def default_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "log_channel_id": 0,
        "quarantine_role_id": 0,
        "staff_role_ids": [],
        "exempt_role_ids": [],
        "exempt_channel_ids": [],
        "spam_count": 8,
        "spam_window": 3,
        "spam_action": "timeout",
        "timeout_minutes": 10,
        "raid_min_accounts": 5,
        "raid_window": 10,
        "raid_account_hours": 24,
        "mention_limit": 8,
        "block_links": False,
        "allowed_domains": [],
        "blocked_words": [],
        "raid_lockdown": True,
    }


def load_store() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    for key in ("guilds", "cases", "locks"):
        data.setdefault(key, {})
    return data


def save_store(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def parse_ids(value: str, limit: int = 25) -> list[int]:
    result: list[int] = []
    for chunk in re.split(r"[,\s]+", value.strip()):
        if not chunk:
            continue
        digits = re.sub(r"\D", "", chunk)
        if not 15 <= len(digits) <= 25:
            raise ValueError
        result.append(int(digits))
        if len(result) > limit:
            raise ValueError
    return result


def parse_id(value: str) -> int:
    digits = re.sub(r"\D", "", value.strip())
    if not 15 <= len(digits) <= 25:
        raise ValueError
    return int(digits)


def normalize_words(value: str, limit: int = 40) -> list[str]:
    words: list[str] = []
    for chunk in value.split(","):
        token = TOKEN_RE.sub("", chunk.strip().lower())
        if token and len(token) <= 40 and token not in words:
            words.append(token)
        if len(words) >= limit:
            break
    return words


def domain_allowed(url: str, config: dict) -> bool:
    match = URL_RE.search(url)
    if match is None:
        return True
    host = match.group(1).lower().removeprefix("www.")
    for allowed in config.get("allowed_domains", []):
        clean = str(allowed).lower().removeprefix("www.")
        if host == clean or host.endswith("." + clean):
            return True
    return False


def has_blocked_word(content: str, config: dict) -> str | None:
    tokens = [token.lower() for token in TOKEN_RE.findall(content)]
    for word in config.get("blocked_words", []):
        if word in tokens:
            return word
    return None


class LimitsModal(discord.ui.Modal, title="Limites de moderação preventiva"):
    spam_count = discord.ui.TextInput(label="Mensagens para spam", max_length=3)
    spam_window = discord.ui.TextInput(label="Janela do spam (s)", max_length=3)
    timeout_minutes = discord.ui.TextInput(label="Timeout (min)", max_length=4)
    mention_limit = discord.ui.TextInput(label="Limite de menções", max_length=3)

    def __init__(self, cog: "PreventiveModerationCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.spam_count.default = str(config["spam_count"])
        self.spam_window.default = str(config["spam_window"])
        self.timeout_minutes.default = str(config["timeout_minutes"])
        self.mention_limit.default = str(config["mention_limit"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "spam_count": int(self.spam_count.value),
                "spam_window": int(self.spam_window.value),
                "timeout_minutes": int(self.timeout_minutes.value),
                "mention_limit": int(self.mention_limit.value),
            }
            if not (
                3 <= values["spam_count"] <= 50
                and 1 <= values["spam_window"] <= 60
                and 1 <= values["timeout_minutes"] <= 1440
                and 2 <= values["mention_limit"] <= 50
            ):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Valores fora da faixa. Use: spam 3-50, janela 1-60s, "
                "timeout 1-1440min e menções 2-50.",
                ephemeral=True,
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Limites atualizados.", ephemeral=True)


class RaidModal(discord.ui.Modal, title="Detecção de raid"):
    raid_min_accounts = discord.ui.TextInput(label="Contas novas no raid", max_length=3)
    raid_window = discord.ui.TextInput(label="Janela do raid (s)", max_length=3)
    raid_account_hours = discord.ui.TextInput(label="Idade da conta (h)", max_length=4)
    raid_lockdown = discord.ui.TextInput(label="Lockdown automático (true/false)", max_length=5)

    def __init__(self, cog: "PreventiveModerationCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.raid_min_accounts.default = str(config["raid_min_accounts"])
        self.raid_window.default = str(config["raid_window"])
        self.raid_account_hours.default = str(config["raid_account_hours"])
        self.raid_lockdown.default = "true" if config.get("raid_lockdown") else "false"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        flag = self.raid_lockdown.value.strip().lower()
        if flag not in ("true", "false"):
            await interaction.response.send_message("Use `true` ou `false`.", ephemeral=True)
            return
        try:
            values = {
                "raid_min_accounts": int(self.raid_min_accounts.value),
                "raid_window": int(self.raid_window.value),
                "raid_account_hours": int(self.raid_account_hours.value),
                "raid_lockdown": flag == "true",
            }
            if not (
                2 <= values["raid_min_accounts"] <= 30
                and 1 <= values["raid_window"] <= 120
                and 1 <= values["raid_account_hours"] <= 720
            ):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Use: contas 2-30, janela 1-120s e idade 1-720h.", ephemeral=True
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Raid atualizado.", ephemeral=True)


class WordsModal(discord.ui.Modal, title="Filtro de palavras e links"):
    blocked = discord.ui.TextInput(
        label="Palavras bloqueadas",
        placeholder="spam, palavrão, golpe",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=600,
    )
    allowed = discord.ui.TextInput(
        label="Domínios permitidos",
        placeholder="youtube.com, discord.com",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=400,
    )
    block_links = discord.ui.TextInput(
        label="Bloquear links (true/false)",
        max_length=5,
    )

    def __init__(self, cog: "PreventiveModerationCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.blocked.default = ", ".join(config.get("blocked_words", []))
        self.allowed.default = ", ".join(config.get("allowed_domains", []))
        self.block_links.default = "true" if config.get("block_links") else "false"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        flag = self.block_links.value.strip().lower()
        if flag not in ("true", "false"):
            await interaction.response.send_message("Use `true` ou `false` em Bloquear links.", ephemeral=True)
            return
        config = self.cog.config(self.guild_id)
        config["blocked_words"] = normalize_words(self.blocked.value)
        config["allowed_domains"] = normalize_words(self.allowed.value)
        config["block_links"] = flag == "true"
        self.cog.save()
        await interaction.response.send_message(
            f"Filtro salvo: {len(config['blocked_words'])} palavras, "
            f"{len(config['allowed_domains'])} domínios, links {'bloqueados' if config['block_links'] else 'livres'}.",
            ephemeral=True,
        )


class AccessModal(discord.ui.Modal, title="Canais, cargos e permissões"):
    log_channel = discord.ui.TextInput(label="ID do canal de log", required=False, max_length=25)
    quarantine_role = discord.ui.TextInput(label="ID do cargo de quarentena", required=False, max_length=25)
    staff_roles = discord.ui.TextInput(label="IDs dos cargos da equipe", style=discord.TextStyle.paragraph, required=False, max_length=600)
    exempt_roles = discord.ui.TextInput(label="IDs dos cargos isentos", style=discord.TextStyle.paragraph, required=False, max_length=600)
    exempt_channels = discord.ui.TextInput(label="IDs dos canais isentos", style=discord.TextStyle.paragraph, required=False, max_length=600)

    def __init__(self, cog: "PreventiveModerationCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.log_channel.default = str(config.get("log_channel_id") or "")
        self.quarantine_role.default = str(config.get("quarantine_role_id") or "")
        self.staff_roles.default = ", ".join(str(value) for value in config.get("staff_role_ids", []))
        self.exempt_roles.default = ", ".join(str(value) for value in config.get("exempt_role_ids", []))
        self.exempt_channels.default = ", ".join(str(value) for value in config.get("exempt_channel_ids", []))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            log_id = parse_id(self.log_channel.value) if self.log_channel.value.strip() else 0
            quarantine_id = parse_id(self.quarantine_role.value) if self.quarantine_role.value.strip() else 0
            staff = parse_ids(self.staff_roles.value)
            exempt_roles = parse_ids(self.exempt_roles.value)
            exempt_channels = parse_ids(self.exempt_channels.value)
        except ValueError:
            await interaction.response.send_message(
                "ID inválido. Use IDs numéricos do Discord separados por vírgula.", ephemeral=True
            )
            return
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use dentro de um servidor.", ephemeral=True)
            return
        if log_id and guild.get_channel(log_id) is None:
            await interaction.response.send_message("Canal de log não encontrado neste servidor.", ephemeral=True)
            return
        for role_id in (quarantine_id, *staff, *exempt_roles):
            if role_id and guild.get_role(role_id) is None:
                await interaction.response.send_message(f"Cargo `{role_id}` não encontrado.", ephemeral=True)
                return
        config = self.cog.config(self.guild_id)
        config.update({
            "log_channel_id": log_id,
            "quarantine_role_id": quarantine_id,
            "staff_role_ids": staff,
            "exempt_role_ids": exempt_roles,
            "exempt_channel_ids": exempt_channels,
        })
        self.cog.save()
        await interaction.response.send_message("Acessos e canais salvos.", ephemeral=True)


class ConfirmLockdownView(discord.ui.View):
    def __init__(self, cog: "PreventiveModerationCog", guild_id: int, requester_id: int):
        super().__init__(timeout=120)
        self.cog = cog
        self.guild_id = guild_id
        self.requester_id = requester_id

    async def guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Este painel não é seu.", ephemeral=True)
            return False
        if not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem fazer lockdown.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirmar lockdown", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.guard(interaction) or interaction.guild is None:
            return
        changed, failed = await self.cog.lockdown_guild(interaction.guild, self.requester_id)
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="Lockdown aplicado",
                description=f"Canais travados: **{changed}**. Falhas: **{failed}**.",
                color=discord.Color.red(),
            ),
            view=None,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Este painel não é seu.", ephemeral=True)
            return
        await interaction.response.edit_message(content="Lockdown cancelado.", embed=None, view=None)


class PreventDashboard(discord.ui.View):
    def __init__(self, cog: "PreventiveModerationCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        add_language_button(self, guild_id)

    async def manager(self, interaction: discord.Interaction) -> bool:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem alterar a moderação.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Limites", style=discord.ButtonStyle.primary, row=0)
    async def limits(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(LimitsModal(self.cog, self.guild_id))

    @discord.ui.button(label="Palavras e links", style=discord.ButtonStyle.secondary, row=0)
    async def words(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(WordsModal(self.cog, self.guild_id))

    @discord.ui.button(label="Cargos e canais", style=discord.ButtonStyle.secondary, row=0)
    async def access(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(AccessModal(self.cog, self.guild_id))

    @discord.ui.button(label="Ativar / Desativar", style=discord.ButtonStyle.secondary, row=0)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.manager(interaction):
            return
        config = self.cog.config(self.guild_id)
        config["enabled"] = not config.get("enabled", True)
        self.cog.save()
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(self.guild_id),
            view=PreventDashboard(self.cog, self.guild_id),
        )

    @discord.ui.button(label="Raid lockdown", style=discord.ButtonStyle.danger, row=1)
    async def lockdown(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.manager(interaction):
            return
        await interaction.response.send_message(
            embed=discord.Embed(
                title="Confirmar lockdown",
                description="Todos os canais de texto que o bot pode editar terão envio bloqueado para @everyone.",
                color=discord.Color.orange(),
            ),
            view=ConfirmLockdownView(self.cog, self.guild_id, interaction.user.id),
            ephemeral=True,
        )

    @discord.ui.button(label="Reabrir canais", style=discord.ButtonStyle.success, row=1)
    async def unlock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.manager(interaction) or interaction.guild is None:
            return
        changed, failed = await self.cog.unlock_guild(interaction.guild, interaction.user.id)
        await interaction.response.send_message(
            f"Canais restaurados: **{changed}**. Falhas: **{failed}**.", ephemeral=True
        )

    @discord.ui.button(label="Estatísticas", style=discord.ButtonStyle.secondary, row=1)
    async def stats(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            embed=self.cog.stats_embed(self.guild_id, interaction.guild), ephemeral=True
        )

    @discord.ui.button(label="Últimos casos", style=discord.ButtonStyle.secondary, row=1)
    async def cases(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            embed=self.cog.cases_embed(self.guild_id), ephemeral=True
        )

    @discord.ui.button(label="Raid", style=discord.ButtonStyle.secondary, row=2)
    async def raid(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(RaidModal(self.cog, self.guild_id))

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=2)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(self.guild_id),
            view=PreventDashboard(self.cog, self.guild_id),
        )


class PreventiveModerationCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = load_store()
        self.dirty = False
        self.save_task = asyncio.create_task(self.save_loop())
        self.spam_hits: dict[int, dict[int, list[int]]] = {}
        self.raid_hits: dict[int, list[tuple[int, int]]] = {}

    def save(self) -> None:
        save_store(self.data)
        self.dirty = False

    async def save_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(30)
                if self.dirty:
                    self.save()
        except asyncio.CancelledError:
            self.save()
            raise

    async def cog_unload(self) -> None:
        self.save_task.cancel()

    def config(self, guild_id: int) -> dict:
        config = self.data["guilds"].setdefault(str(guild_id), default_config())
        base = default_config()
        for key, value in base.items():
            config.setdefault(key, value)
        return config

    def cases(self, guild_id: int) -> list[dict]:
        return self.data["cases"].setdefault(str(guild_id), [])

    def record_case(
        self,
        guild_id: int,
        kind: str,
        user_id: int,
        channel_id: int,
        action: str,
        detail: str,
        moderator_id: int = 0,
    ) -> dict:
        entry = {
            "at": int(time.time()),
            "kind": kind,
            "user_id": user_id,
            "channel_id": channel_id,
            "action": action,
            "detail": detail[:180],
            "moderator_id": moderator_id,
        }
        cases = self.cases(guild_id)
        cases.append(entry)
        del cases[:-MAX_CASES]
        self.dirty = True
        return entry

    async def send_log(self, guild: discord.Guild, config: dict, entry: dict) -> None:
        channel_id = int(config.get("log_channel_id") or 0)
        channel = guild.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel) or not guild.me:
            return
        if not channel.permissions_for(guild.me).send_messages or not channel.permissions_for(guild.me).embed_links:
            return
        embed = discord.Embed(
            title=f"Preventivo: {ACTION_LABELS.get(entry['kind'], entry['kind'])}",
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Membro", value=f"<@{entry['user_id']}>", inline=True)
        embed.add_field(name="Canal", value=f"<#{entry['channel_id']}>" if entry["channel_id"] else "—", inline=True)
        embed.add_field(name="Ação", value=entry["action"], inline=True)
        embed.add_field(name="Detalhe", value=entry["detail"] or "—", inline=False)
        roles = {int(value) for value in config.get("staff_role_ids", [])}
        allowed = discord.AllowedMentions(roles=bool(roles))
        content = " ".join(f"<@&{role}>" for role in sorted(roles)) if roles else None
        try:
            await channel.send(content=content, embed=embed, allowed_mentions=allowed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    def is_exempt(self, guild: discord.Guild, member: discord.Member, config: dict) -> bool:
        if member.id == guild.owner_id or member.guild_permissions.administrator:
            return True
        role_ids = {role.id for role in member.roles}
        if role_ids & {int(value) for value in config.get("exempt_role_ids", [])}:
            return True
        if role_ids & {int(value) for value in config.get("staff_role_ids", [])}:
            return True
        return False

    def can_punish(self, guild: discord.Guild, member: discord.Member) -> bool:
        if guild.me is None or member.id == guild.owner_id:
            return False
        if not guild.me.guild_permissions.moderate_members:
            return False
        return member.top_role < guild.me.top_role and not member.guild_permissions.administrator

    async def timeout_member(
        self,
        guild: discord.Guild,
        member: discord.Member,
        config: dict,
        kind: str,
        detail: str,
        channel_id: int,
    ) -> bool:
        if not self.can_punish(guild, member):
            return False
        minutes = max(1, min(1440, int(config.get("timeout_minutes", 10))))
        try:
            await member.timeout(timedelta(minutes=minutes), reason=f"King XF preventivo: {kind}")
        except (discord.Forbidden, discord.HTTPException):
            return False
        entry = self.record_case(guild.id, kind, member.id, channel_id, f"Timeout {minutes} min", detail)
        await self.send_log(guild, config, entry)
        return True

    async def delete_message(
        self,
        message: discord.Message,
        config: dict,
        kind: str,
        detail: str,
    ) -> None:
        try:
            await message.delete(reason=f"King XF preventivo: {kind}")
        except (discord.Forbidden, discord.HTTPException):
            pass
        entry = self.record_case(
            message.guild.id, kind, message.author.id, message.channel.id, "Mensagem removida", detail
        )
        await self.send_log(message.guild, config, entry)

    async def lockdown_guild(self, guild: discord.Guild, moderator_id: int) -> tuple[int, int]:
        config = self.config(guild.id)
        changed = 0
        failed = 0
        records: dict[str, dict] = {}
        if guild.me is None or not guild.me.guild_permissions.manage_channels:
            return 0, len(guild.text_channels)
        for channel in guild.text_channels:
            try:
                overwrite = channel.overwrites_for(guild.default_role)
                records[str(channel.id)] = {
                    "allow": overwrite.pair()[0],
                    "deny": overwrite.pair()[1],
                    "synced": channel.permissions_synced,
                }
                await channel.set_permissions(
                    guild.default_role,
                    send_messages=False,
                    reason=f"King XF lockdown por {moderator_id}",
                )
                changed += 1
            except (discord.Forbidden, discord.HTTPException):
                failed += 1
        self.data["locks"].setdefault(str(guild.id), {})["active"] = records
        entry = self.record_case(guild.id, "lockdown", moderator_id, 0, "Lockdown", f"{changed} canais travados", moderator_id)
        await self.send_log(guild, config, entry)
        self.save()
        return changed, failed

    async def unlock_guild(self, guild: discord.Guild, moderator_id: int) -> tuple[int, int]:
        config = self.config(guild.id)
        record = self.data["locks"].get(str(guild.id), {}).pop("active", None)
        if not record:
            return 0, 0
        changed = 0
        failed = 0
        for channel_id, values in record.items():
            channel = guild.get_channel(int(channel_id))
            if not isinstance(channel, discord.TextChannel):
                continue
            try:
                if values.get("synced") and channel.category is not None:
                    await channel.edit(sync_permissions=True, reason="King XF unlock")
                else:
                    overwrite = discord.PermissionOverwrite.from_pair(
                        int(values["allow"]), int(values["deny"])
                    )
                    await channel.set_permissions(
                        guild.default_role, overwrite=overwrite, reason="King XF unlock"
                    )
                changed += 1
            except (discord.Forbidden, discord.HTTPException):
                failed += 1
        entry = self.record_case(guild.id, "unlock", moderator_id, 0, "Reabertura", f"{changed} canais restaurados", moderator_id)
        await self.send_log(guild, config, entry)
        self.save()
        return changed, failed

    async def handle_raid(self, guild: discord.Guild, member: discord.Member, config: dict) -> None:
        now = int(time.time())
        hits = self.raid_hits.setdefault(guild.id, [])
        age_hours = (discord.utils.utcnow() - member.created_at).total_seconds() / 3600
        if age_hours > int(config.get("raid_account_hours", 24)):
            return
        hits.append((now, member.id))
        window = max(1, int(config.get("raid_window", 10)))
        self.raid_hits[guild.id] = [hit for hit in hits if now - hit[0] <= window]
        if len(self.raid_hits[guild.id]) < max(2, int(config.get("raid_min_accounts", 5))):
            return
        detected = len(self.raid_hits[guild.id])
        self.raid_hits[guild.id] = []
        entry = self.record_case(
            guild.id, "raid", member.id, 0, "Lockdown automático",
            f"{detected} contas novas em {window}s", 0
        )
        await self.send_log(guild, config, entry)
        if config.get("raid_lockdown", True):
            await self.lockdown_guild(guild, 0)

    async def apply_content_rules(self, message: discord.Message, config: dict) -> bool:
        content = message.content
        if config.get("block_links") and not domain_allowed(content, config):
            await self.delete_message(message, config, "link", content[:180])
            return True
        word = has_blocked_word(content, config)
        if word:
            await self.delete_message(message, config, "word", f"termo: {word}")
            return True
        if len(message.mentions) >= max(2, int(config.get("mention_limit", 8))):
            action = str(config.get("spam_action", "timeout"))
            if action == "delete":
                await self.delete_message(message, config, "mention", f"{len(message.mentions)} menções")
            else:
                await self.timeout_member(
                    message.guild, message.author, config, "mention",
                    f"{len(message.mentions)} menções", message.channel.id
                )
            return True
        return False

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        config = self.config(message.guild.id)
        if not config.get("enabled", True):
            return
        if message.channel.id in {int(value) for value in config.get("exempt_channel_ids", [])}:
            return
        if self.is_exempt(message.guild, message.author, config):
            return
        await self.handle_raid(message.guild, message.author, config)
        now = int(time.time())
        window = max(1, int(config.get("spam_window", 3)))
        hits = self.spam_hits.setdefault(message.guild.id, {}).setdefault(message.author.id, [])
        hits[:] = [stamp for stamp in hits if now - stamp <= window]
        hits.append(now)
        threshold = max(3, int(config.get("spam_count", 8)))
        if len(hits) >= threshold:
            count = len(hits)
            hits.clear()
            action = str(config.get("spam_action", "timeout"))
            detail = f"{count} mensagens em {window}s"
            if action == "delete":
                await self.delete_message(message, config, "spam", detail)
            elif action == "lock":
                await self.lockdown_guild(message.guild, message.author.id)
            else:
                await self.timeout_member(
                    message.guild, message.author, config, "spam", detail, message.channel.id
                )
            return
        await self.apply_content_rules(message, config)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if before.content == after.content or after.guild is None or after.author.bot:
            return
        if not isinstance(after.author, discord.Member):
            return
        config = self.config(after.guild.id)
        if not config.get("enabled", True):
            return
        if after.channel.id in {int(value) for value in config.get("exempt_channel_ids", [])}:
            return
        if self.is_exempt(after.guild, after.author, config):
            return
        await self.apply_content_rules(after, config)

    def dashboard_embed(self, guild_id: int) -> discord.Embed:
        config = self.config(guild_id)
        status = "ATIVO" if config.get("enabled") else "DESATIVADO"
        embed = discord.Embed(
            title="Painel de moderação preventiva",
            color=discord.Color.green() if config.get("enabled") else discord.Color.greyple(),
        )
        log_id = int(config.get("log_channel_id") or 0)
        log_text = f"<#{log_id}>" if log_id else "não configurado"
        embed.description = (
            f"Status: **{status}**\n"
            f"Spam: {config['spam_count']} mensagens / {config['spam_window']}s → {config['spam_action']}\n"
            f"Timeout: {config['timeout_minutes']} min\n"
            f"Raid: {config['raid_min_accounts']} contas novas / {config['raid_window']}s\n"
            f"Menções: {config['mention_limit']}\n"
            f"Links bloqueados: {'sim' if config['block_links'] else 'não'}\n"
            f"Palavras bloqueadas: {len(config.get('blocked_words', []))}\n"
            f"Domínios permitidos: {len(config.get('allowed_domains', []))}\n"
            f"Log: {log_text}"
        )
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def stats_embed(self, guild_id: int, guild: discord.Guild | None) -> discord.Embed:
        cases = self.cases(guild_id)
        now = int(time.time())
        day = [case for case in cases if now - int(case.get("at", 0)) <= 86400]
        counts: dict[str, int] = {}
        for case in day:
            key = ACTION_LABELS.get(case.get("kind", ""), case.get("kind", "?"))
            counts[key] = counts.get(key, 0) + 1
        embed = discord.Embed(title="Estatísticas de moderação preventiva", color=discord.Color.blurple())
        embed.add_field(name="Casos nas últimas 24h", value=str(len(day)), inline=True)
        embed.add_field(name="Total registrado", value=str(len(cases)), inline=True)
        embed.add_field(name="Lockdown ativo", value="sim" if self.data["locks"].get(str(guild_id), {}).get("active") else "não", inline=True)
        lines = [f"{kind}: **{count}**" for kind, count in sorted(counts.items())]
        embed.add_field(name="Por tipo", value="\n".join(lines) if lines else "Nenhum caso recente.", inline=False)
        if guild is not None:
            embed.set_footer(text=guild.name)
        return embed

    def cases_embed(self, guild_id: int) -> discord.Embed:
        cases = self.cases(guild_id)
        embed = discord.Embed(title="Últimos casos", color=discord.Color.blurple())
        if not cases:
            embed.description = "Nenhum caso registrado."
            return embed
        lines = []
        for case in cases[-10:][::-1]:
            when = time.strftime("%d/%m %H:%M", time.gmtime(int(case.get("at", 0))))
            label = ACTION_LABELS.get(case.get("kind", ""), case.get("kind", "?"))
            lines.append(
                f"`{when}` **{label}** <@{case.get('user_id', 0)}> — {case.get('action', '—')} | {case.get('detail', '')[:60]}"
            )
        embed.description = "\n".join(lines)
        return embed

    @app_commands.command(name="preventpanel", description="Abrir o painel de moderação preventiva.")
    async def preventpanel(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use dentro de um servidor.", ephemeral=True)
            return
        if not is_server_manager(interaction) and not interaction.user.guild_permissions.moderate_members:
            await interaction.response.send_message("Você precisa de permissão de moderação.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild.id),
            view=PreventDashboard(self, interaction.guild.id),
            ephemeral=True,
        )

    @app_commands.command(name="modstats", description="Ver estatísticas da moderação preventiva.")
    async def modstats(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use dentro de um servidor.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.stats_embed(interaction.guild.id, interaction.guild), ephemeral=True
        )

    @app_commands.command(name="modcases", description="Ver os últimos casos de moderação preventiva.")
    async def modcases(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use dentro de um servidor.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self.cases_embed(interaction.guild.id), ephemeral=True)

    @app_commands.command(name="modlock", description="Travar todos os canais de texto do servidor.")
    async def modlock(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem usar este comando.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=discord.Embed(
                title="Confirmar lockdown",
                description="Isso bloqueia o envio de mensagens para @everyone em todos os canais que o bot pode editar.",
                color=discord.Color.orange(),
            ),
            view=ConfirmLockdownView(self, interaction.guild.id, interaction.user.id),
            ephemeral=True,
        )

    @app_commands.command(name="modunlock", description="Restaurar os canais travados pelo lockdown.")
    async def modunlock(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem usar este comando.", ephemeral=True)
            return
        changed, failed = await self.unlock_guild(interaction.guild, interaction.user.id)
        await interaction.response.send_message(
            f"Canais restaurados: **{changed}**. Falhas: **{failed}**.", ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PreventiveModerationCog(bot))
