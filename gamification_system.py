"""Gamificação pura do King XF: XP, níveis, missões e rankings."""

import asyncio
import json
import random
import re
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button, is_server_manager


DATA_FILE = Path(__file__).resolve().parent / "gamification_data.json"
MESSAGE_XP_COOLDOWN = 45
SAVE_INTERVAL = 30
MAX_LEVEL = 1000

DEFAULT_CONFIG: dict[str, Any] = {
    "daily_xp": 80,
    "message_xp": 10,
    "level_roles": {},
}

DAILY_MISSIONS = {
    "chat10": {"label": "Send 10 messages", "goal": 10, "xp": 30, "stat": "messages"},
    "daily1": {"label": "Claim your daily check-in", "goal": 1, "xp": 35, "stat": "dailies"},
    "ship1": {"label": "Use /ship once", "goal": 1, "xp": 20, "stat": "ships"},
}

WEEKLY_MISSIONS = {
    "xp500": {"label": "Earn 500 XP", "goal": 500, "xp": 120, "stat": "xp_earned"},
    "chat100": {"label": "Send 100 messages", "goal": 100, "xp": 100, "stat": "messages"},
}

ALL_MISSIONS = {**DAILY_MISSIONS, **WEEKLY_MISSIONS}


def load_store() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("guilds", {})
    data.setdefault("accounts", {})
    return data


def save_store(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def new_account() -> dict:
    return {
        "xp": 0,
        "total_xp": 0,
        "level": 1,
        "streak": 0,
        "daily_date": "",
        "message_at": 0,
        "ship_at": 0,
        "missions": {"daily": {}, "weekly": {}},
        "stats": {"messages": 0, "dailies": 0, "ships": 0, "earned": 0},
    }


def xp_needed(level: int) -> int:
    return 100 + max(0, level - 1) * 75


def utc_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utc_week() -> str:
    return datetime.now(timezone.utc).strftime("%G-W%V")


def parse_role_map(value: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for chunk in value.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = re.fullmatch(r"(\d{1,3})\s*:\s*(\d{15,25})", chunk)
        if not match:
            raise ValueError
        level = int(match.group(1))
        role_id = int(match.group(2))
        if not 1 <= level <= MAX_LEVEL:
            raise ValueError
        result[str(level)] = role_id
        if len(result) > 20:
            raise ValueError
    return result


class ConfigModal(discord.ui.Modal, title="Configurar gamificação"):
    daily_xp = discord.ui.TextInput(label="XP do check-in diário", max_length=6)
    message_xp = discord.ui.TextInput(label="XP por mensagem", max_length=4)

    def __init__(self, cog: "GamificationCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.daily_xp.default = str(config["daily_xp"])
        self.message_xp.default = str(config["message_xp"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            daily = int(self.daily_xp.value)
            message = int(self.message_xp.value)
            if not (1 <= daily <= 100_000 and 1 <= message <= 50):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Use inteiros: check-in de 1 a 100.000 XP e mensagem de 1 a 50 XP.",
                ephemeral=True,
            )
            return
        config = self.cog.config(self.guild_id)
        config["daily_xp"] = daily
        config["message_xp"] = message
        self.cog.save()
        await interaction.response.send_message("Configuração salva.", ephemeral=True)


class LevelRolesModal(discord.ui.Modal, title="Cargos por nível"):
    roles = discord.ui.TextInput(
        label="Nível:ID do cargo",
        placeholder="1:123456789012345678, 5:987654321098765432",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=600,
    )

    def __init__(self, cog: "GamificationCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        current = self.cog.config(guild_id).get("level_roles", {})
        self.roles.default = ", ".join(f"{level}:{role}" for level, role in current.items())

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed = parse_role_map(self.roles.value)
        except ValueError:
            await interaction.response.send_message(
                "Formato inválido. Use `nível:id_do_cargo` separado por vírgulas, até 20 pares.",
                ephemeral=True,
            )
            return
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        for role_id in parsed.values():
            if guild.get_role(role_id) is None:
                await interaction.response.send_message(f"Cargo `{role_id}` não existe aqui.", ephemeral=True)
                return
        self.cog.config(self.guild_id)["level_roles"] = parsed
        self.cog.save()
        await interaction.response.send_message("Cargos por nível salvos.", ephemeral=True)


class GamificationDashboard(discord.ui.View):
    def __init__(self, cog: "GamificationCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        add_language_button(self, guild_id)

    @discord.ui.button(label="Configurar", style=discord.ButtonStyle.primary)
    async def configure(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem configurar.", ephemeral=True)
            return
        await interaction.response.send_modal(ConfigModal(self.cog, self.guild_id))

    @discord.ui.button(label="Cargos por nível", style=discord.ButtonStyle.secondary)
    async def level_roles(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem configurar cargos.", ephemeral=True)
            return
        await interaction.response.send_modal(LevelRolesModal(self.cog, self.guild_id))

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(self.guild_id),
            view=GamificationDashboard(self.cog, self.guild_id),
        )


class MissionView(discord.ui.View):
    def __init__(self, cog: "GamificationCog", guild_id: int, user_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.user_id = user_id
        account = cog.account(guild_id, user_id)
        for index, (key, mission) in enumerate(ALL_MISSIONS.items()):
            period = "daily" if key in DAILY_MISSIONS else "weekly"
            state = cog.period_state(account, period)
            progress = min(int(state["stats"].get(mission["stat"], 0)), mission["goal"])
            claimed = key in state["claimed"]
            button = discord.ui.Button(
                label=f"{mission['label']} [{progress}/{mission['goal']}]"[:78],
                style=discord.ButtonStyle.success if progress >= mission["goal"] and not claimed else discord.ButtonStyle.secondary,
                disabled=claimed,
                custom_id=f"mission:{key}",
                row=index // 5,
            )
            button.callback = self.make_callback(key)
            self.add_item(button)

    def make_callback(self, key: str):
        async def callback(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("Essas missões não são suas.", ephemeral=True)
                return
            account = self.cog.account(self.guild_id, self.user_id)
            reward = self.cog.claim_mission(account, key)
            if reward is None:
                await interaction.response.send_message("Missão não concluída ou já resgatada.", ephemeral=True)
                return
            guild = interaction.guild
            member = interaction.user if isinstance(interaction.user, discord.Member) else None
            levels = 0
            if guild and member:
                levels = await self.cog.award_xp(account, guild, member, reward["xp"])
            self.cog.save()
            await interaction.response.edit_message(
                embed=self.cog.mission_embed(self.guild_id, self.user_id),
                view=MissionView(self.cog, self.guild_id, self.user_id),
            )
            extra = " Novo nível!" if levels else ""
            await interaction.followup.send(f"Missão resgatada: {reward['xp']} XP.{extra}", ephemeral=True)

        return callback


class GamificationCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = load_store()
        self.dirty = False
        self.save_task = asyncio.create_task(self.save_loop())

    def save(self) -> None:
        save_store(self.data)
        self.dirty = False

    async def save_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(SAVE_INTERVAL)
                if self.dirty:
                    self.save()
        except asyncio.CancelledError:
            self.save()
            raise

    async def cog_unload(self) -> None:
        self.save_task.cancel()

    def mark_dirty(self) -> None:
        self.dirty = True

    def config(self, guild_id: int) -> dict:
        config = self.data.setdefault("guilds", {}).setdefault(str(guild_id), deepcopy(DEFAULT_CONFIG))
        for key, value in DEFAULT_CONFIG.items():
            config.setdefault(key, deepcopy(value))
        return config

    def account(self, guild_id: int, user_id: int) -> dict:
        accounts = self.data.setdefault("accounts", {}).setdefault(str(guild_id), {})
        account = accounts.setdefault(str(user_id), new_account())
        for key, value in new_account().items():
            account.setdefault(key, deepcopy(value))
        for period in ("daily", "weekly"):
            account["missions"].setdefault(period, {})
        return account

    def period_key(self, period: str) -> str:
        return utc_date() if period == "daily" else utc_week()

    def period_state(self, account: dict, period: str) -> dict:
        state = account["missions"].setdefault(period, {})
        key = self.period_key(period)
        if state.get("period") != key:
            state.clear()
            state["period"] = key
            state["stats"] = {}
            state["claimed"] = []
        state.setdefault("stats", {})
        state.setdefault("claimed", [])
        return state

    def bump(self, account: dict, stat: str, amount: int = 1) -> None:
        for period in ("daily", "weekly"):
            state = self.period_state(account, period)
            current = int(state["stats"].get(stat, 0))
            state["stats"][stat] = min(1_000_000, current + amount)
        self.mark_dirty()

    def claim_mission(self, account: dict, key: str) -> dict | None:
        mission = ALL_MISSIONS.get(key)
        if mission is None:
            return None
        period = "daily" if key in DAILY_MISSIONS else "weekly"
        state = self.period_state(account, period)
        if key in state["claimed"]:
            return None
        if int(state["stats"].get(mission["stat"], 0)) < mission["goal"]:
            return None
        state["claimed"].append(key)
        self.mark_dirty()
        return {"xp": mission["xp"]}

    async def award_xp(self, account: dict, guild: discord.Guild, member: discord.Member, amount: int) -> int:
        if amount <= 0:
            return 0
        granted = min(amount, 100_000)
        account["xp"] += granted
        account["total_xp"] += granted
        account["stats"]["earned"] += granted
        levels_gained = 0
        while account["xp"] >= xp_needed(int(account["level"])) and int(account["level"]) < MAX_LEVEL:
            account["xp"] -= xp_needed(int(account["level"]))
            account["level"] += 1
            levels_gained += 1
        if levels_gained:
            await self.apply_level_roles(guild, member, int(account["level"]))
        self.bump(account, "xp_earned", granted)
        self.mark_dirty()
        return levels_gained

    async def apply_level_roles(self, guild: discord.Guild, member: discord.Member, level: int) -> None:
        role_map = self.config(guild.id).get("level_roles", {})
        if not role_map or guild.me is None or not guild.me.guild_permissions.manage_roles:
            return
        for threshold, role_id in role_map.items():
            if level < int(threshold):
                continue
            role = guild.get_role(int(role_id))
            if role is None or role in member.roles or role >= guild.me.top_role:
                continue
            try:
                await member.add_roles(role, reason="King XF level reward")
            except (discord.Forbidden, discord.HTTPException):
                break

    def dashboard_embed(self, guild_id: int) -> discord.Embed:
        config = self.config(guild_id)
        embed = discord.Embed(title="Painel de gamificação", color=discord.Color.gold())
        embed.description = (
            f"XP por mensagem: {config['message_xp']}\n"
            f"Check-in diário: {config['daily_xp']} XP\n"
            f"Cargos por nível: {len(config.get('level_roles', {}))}\n\n"
            "Use os botões para ajustar XP e cargos. Não há moeda, loja ou apostas neste módulo."
        )
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def mission_embed(self, guild_id: int, user_id: int) -> discord.Embed:
        account = self.account(guild_id, user_id)
        embed = discord.Embed(title="Missões do King XF", color=discord.Color.blurple())
        embed.description = (
            "Resgate as missões concluídas com os botões abaixo. "
            "Diárias renovam a cada dia; semanais renovam na segunda-feira (UTC)."
        )
        for label, group, period in (
            ("Diárias", DAILY_MISSIONS, "daily"),
            ("Semanais", WEEKLY_MISSIONS, "weekly"),
        ):
            state = self.period_state(account, period)
            lines = []
            for key, mission in group.items():
                progress = min(int(state["stats"].get(mission["stat"], 0)), mission["goal"])
                mark = "✅" if key in state["claimed"] else ("✔️" if progress >= mission["goal"] else "⬜")
                lines.append(f"{mark} **{mission['label']}** — {progress}/{mission['goal']} | {mission['xp']} XP")
            embed.add_field(name=label, value="\n".join(lines), inline=False)
        return embed

    @app_commands.command(name="gamdashboard", description="Configure a gamificação do servidor.")
    async def gamdashboard(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Você precisa de Gerenciar Servidor para abrir este painel.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild_id),
            view=GamificationDashboard(self, interaction.guild_id),
            ephemeral=True,
        )

    @app_commands.command(name="profile", description="Veja seu perfil ou o de outro membro.")
    @app_commands.describe(member="Membro opcional")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        target = member or interaction.user
        account = self.account(target.guild.id, target.id)
        needed = xp_needed(int(account["level"]))
        embed = discord.Embed(
            title=f"Perfil de {target.display_name}",
            color=target.color if target.color.value else discord.Color.blurple(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Nível", value=str(account["level"]), inline=True)
        embed.add_field(name="XP", value=f"{account['xp']}/{needed}", inline=True)
        embed.add_field(name="XP total", value=f"{int(account['total_xp']):,}", inline=True)
        embed.add_field(name="Sequência", value=f"{account['streak']} dia(s)", inline=True)
        embed.add_field(name="Mensagens", value=f"{int(account['stats']['messages']):,}", inline=True)
        embed.add_field(name="Missões resgatadas", value=str(len(self.period_state(account, "daily")["claimed"])), inline=True)
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="missions", description="Veja e resgate missões diárias e semanais.")
    async def missions(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.mission_embed(interaction.guild.id, interaction.user.id),
            view=MissionView(self, interaction.guild.id, interaction.user.id),
        )

    @app_commands.command(name="ranking", description="Veja o ranking de XP do servidor.")
    async def ranking(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        accounts = self.data.get("accounts", {}).get(str(interaction.guild.id), {})
        ranking = sorted(accounts.items(), key=lambda pair: int(pair[1].get("total_xp", 0)), reverse=True)[:10]
        lines = [
            f"**{index}.** <@{user_id}> — {int(data.get('total_xp', 0)):,} XP · nível {int(data.get('level', 1))}"
            for index, (user_id, data) in enumerate(ranking, 1)
        ]
        embed = discord.Embed(title="Ranking de XP", color=discord.Color.blurple())
        embed.description = "\n".join(lines) if lines else "Nenhum XP registrado ainda."
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="ship", description="Calcule a compatibilidade divertida entre dois membros.")
    @app_commands.describe(first="Primeiro membro", second="Segundo membro")
    async def ship(
        self,
        interaction: discord.Interaction,
        first: discord.Member,
        second: discord.Member | None = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        partner = second or interaction.user
        now = int(time.time())
        account = self.account(interaction.guild.id, interaction.user.id)
        if now - int(account.get("ship_at", 0)) < 10:
            await interaction.response.send_message("Espere 10 segundos para usar /ship de novo.", ephemeral=True)
            return
        account["ship_at"] = now
        account["stats"]["ships"] += 1
        self.bump(account, "ships")
        self.save()
        pair = tuple(sorted((first.id, partner.id)))
        score = (pair[0] * 31 + pair[1] * 17 + interaction.guild.id) % 101
        await interaction.response.send_message(
            f"💞 **{first.display_name}** + **{partner.display_name}** = **{score}%** de compatibilidade!",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        now = int(time.time())
        account = self.account(message.guild.id, message.author.id)
        if now - int(account.get("message_at", 0)) < MESSAGE_XP_COOLDOWN:
            return
        account["message_at"] = now
        account["stats"]["messages"] += 1
        self.bump(account, "messages")
        xp = int(self.config(message.guild.id)["message_xp"])
        await self.award_xp(account, message.guild, message.author, xp)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GamificationCog(bot))
