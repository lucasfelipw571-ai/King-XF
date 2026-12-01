import asyncio
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button


PROJECT_DIR = Path(__file__).resolve().parent
GIVEAWAY_DATA_FILE = PROJECT_DIR / "giveaways.json"
MAX_GIVEAWAY_SECONDS = 30 * 24 * 60 * 60


def load_store() -> dict:
    if not GIVEAWAY_DATA_FILE.exists():
        return {"giveaways": {}}
    try:
        data = json.loads(GIVEAWAY_DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"giveaways": {}}
    return data if isinstance(data, dict) else {"giveaways": {}}


def save_store(data: dict) -> None:
    temporary = GIVEAWAY_DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(GIVEAWAY_DATA_FILE)


def can_manage_giveaways(interaction: discord.Interaction) -> bool:
    guild = interaction.guild
    user = interaction.user
    return bool(
        guild is not None
        and isinstance(user, discord.Member)
        and (
            user.id == guild.owner_id
            or user.guild_permissions.manage_guild
            or user.guild_permissions.administrator
        )
    )


def duration_seconds(value: str) -> int | None:
    match = re.fullmatch(r"([1-9][0-9]*)([mhd])", value.strip().lower())
    if not match:
        return None
    amount = int(match.group(1))
    multiplier = {"m": 60, "h": 3600, "d": 86400}[match.group(2)]
    seconds = amount * multiplier
    if seconds < 60 or seconds > MAX_GIVEAWAY_SECONDS:
        return None
    return seconds


def giveaway_embed(record: dict, *, ended: bool = False) -> discord.Embed:
    entrants = record.get("entrants", [])
    prize = str(record.get("prize", "Giveaway prize"))
    if ended:
        embed = discord.Embed(
            title="Giveaway Ended",
            description=f"**Prize:** {prize}",
            color=discord.Color.dark_grey(),
        )
        winners = record.get("winners", [])
        winner_text = ", ".join(f"<@{user_id}>" for user_id in winners) if winners else "No valid entries."
        embed.add_field(name="Winner(s)", value=winner_text, inline=False)
        embed.add_field(name="Entries", value=str(len(entrants)), inline=True)
    else:
        end_timestamp = int(float(record["end_at"]))
        embed = discord.Embed(
            title="🎉 Giveaway",
            description=(
                f"**Prize:** {prize}\n\n"
                f"Press **Enter Giveaway** to join.\n"
                f"**Winner(s):** {int(record.get('winner_count', 1))}\n"
                f"**Ends:** <t:{end_timestamp}:F> (<t:{end_timestamp}:R>)"
            ),
            color=discord.Color.gold(),
        )
        embed.add_field(name="Entries", value=str(len(entrants)), inline=True)
    embed.set_footer(text="King XF Giveaways")
    return embed


class GiveawayJoinView(discord.ui.View):
    def __init__(self, cog: "GiveawayCog") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Enter Giveaway",
        emoji="🎉",
        style=discord.ButtonStyle.success,
        custom_id="kingxf:giveaway:enter",
    )
    async def enter(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.cog.enter_giveaway(interaction)


class GiveawayStartModal(discord.ui.Modal, title="Iniciar um sorteio"):
    prize = discord.ui.TextInput(
        label="Prêmio",
        placeholder="O que os membros podem ganhar?",
        max_length=150,
    )
    duration = discord.ui.TextInput(
        label="Duração (exemplo: 30m, 2h, 1d)",
        placeholder="30m",
        max_length=8,
    )
    winner_count = discord.ui.TextInput(
        label="Quantidade de vencedores",
        placeholder="1",
        default="1",
        max_length=2,
    )

    def __init__(self, cog: "GiveawayCog") -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Giveaways can only be started from a server text channel.", ephemeral=True
            )
            return
        if not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can start giveaways.", ephemeral=True
            )
            return
        seconds = duration_seconds(str(self.duration.value))
        try:
            winners = int(str(self.winner_count.value).strip())
        except ValueError:
            winners = 0
        if seconds is None:
            await interaction.response.send_message(
                "Enter a duration from 1 minute to 30 days using `m`, `h`, or `d` (for example `30m`, `2h`, or `1d`).",
                ephemeral=True,
            )
            return
        if winners < 1 or winners > 20:
            await interaction.response.send_message(
                "The number of winners must be between 1 and 20.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        end_at = datetime.now(timezone.utc).timestamp() + seconds
        record = {
            "guild_id": interaction.guild.id,
            "channel_id": interaction.channel.id,
            "prize": str(self.prize.value).strip(),
            "winner_count": winners,
            "end_at": end_at,
            "created_by": interaction.user.id,
            "entrants": [],
            "winners": [],
            "ended": False,
        }
        try:
            message = await interaction.channel.send(
                embed=giveaway_embed(record),
                view=GiveawayJoinView(self.cog),
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I need permission to send messages and embeds in this channel.", ephemeral=True
            )
            return
        record["message_id"] = message.id
        self.cog.data.setdefault("giveaways", {})[str(message.id)] = record
        self.cog.save()
        await interaction.followup.send(
            f"Giveaway created: {message.jump_url}", ephemeral=True
        )


class GiveawayEndModal(discord.ui.Modal, title="Encerrar um sorteio"):
    message_id = discord.ui.TextInput(
        label="ID da mensagem do sorteio",
        placeholder="Clique com o botão direito na mensagem e copie o ID",
        max_length=25,
    )

    def __init__(self, cog: "GiveawayCog") -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can end giveaways.", ephemeral=True
            )
            return
        value = str(self.message_id.value).strip()
        if not value.isdigit():
            await interaction.response.send_message(
                "Enter a numeric giveaway message ID.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog.finish_giveaway(value, expected_guild_id=interaction.guild.id)
        await interaction.followup.send(result, ephemeral=True)


class GiveawayRerollModal(discord.ui.Modal, title="Sortear novos vencedores"):
    message_id = discord.ui.TextInput(
        label="ID da mensagem do sorteio encerrado",
        placeholder="Clique com o botão direito na mensagem e copie o ID",
        max_length=25,
    )

    def __init__(self, cog: "GiveawayCog") -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can reroll giveaways.", ephemeral=True
            )
            return
        value = str(self.message_id.value).strip()
        if not value.isdigit():
            await interaction.response.send_message(
                "Enter a numeric giveaway message ID.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog.reroll_giveaway(value, interaction.guild.id)
        await interaction.followup.send(result, ephemeral=True)


class GiveawayDashboardView(discord.ui.View):
    def __init__(self, cog: "GiveawayCog", guild_id: int) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        add_language_button(self, guild_id)

    @discord.ui.button(label="Iniciar sorteio", emoji="🎉", style=discord.ButtonStyle.success, row=0)
    async def start(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_modal(GiveawayStartModal(self.cog))

    @discord.ui.button(label="Sorteios ativos", emoji="📋", style=discord.ButtonStyle.primary, row=0)
    async def active(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        records = [
            record
            for record in self.cog.data.get("giveaways", {}).values()
            if int(record.get("guild_id", 0)) == interaction.guild.id and not record.get("ended")
        ]
        embed = discord.Embed(title="Sorteios ativos", color=discord.Color.gold())
        if not records:
            embed.description = "Não há sorteios ativos no momento."
        else:
            for record in sorted(records, key=lambda item: float(item.get("end_at", 0)))[:25]:
                channel = interaction.guild.get_channel(int(record.get("channel_id", 0)))
                message_id = int(record.get("message_id", 0))
                channel_label = channel.mention if channel else f"Canal `{record.get('channel_id')}`"
                jump_url = f"https://discord.com/channels/{interaction.guild.id}/{record.get('channel_id')}/{message_id}"
                embed.add_field(
                    name=str(record.get("prize", "Sorteio"))[:256],
                    value=(
                        f"[Abrir sorteio]({jump_url}) • {channel_label}\n"
                        f"Participantes: **{len(record.get('entrants', []))}** • Termina <t:{int(float(record['end_at']))}:R>"
                    ),
                    inline=False,
                )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Encerrar sorteio", emoji="⏹️", style=discord.ButtonStyle.danger, row=0)
    async def end(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_modal(GiveawayEndModal(self.cog))

    @discord.ui.button(label="Sortear novamente", emoji="🔁", style=discord.ButtonStyle.secondary, row=0)
    async def reroll(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_modal(GiveawayRerollModal(self.cog))

    @discord.ui.button(label="Atualizar", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def refresh(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(interaction.guild), view=self
        )


class GiveawayCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.data = load_store()
        self.worker_task: asyncio.Task | None = None

    async def cog_load(self) -> None:
        self.bot.add_view(GiveawayJoinView(self))
        self.worker_task = asyncio.create_task(self.expiration_worker())

    def cog_unload(self) -> None:
        if self.worker_task:
            self.worker_task.cancel()

    def save(self) -> None:
        save_store(self.data)

    def dashboard_embed(self, guild: discord.Guild) -> discord.Embed:
        records = [
            record
            for record in self.data.get("giveaways", {}).values()
            if int(record.get("guild_id", 0)) == guild.id
        ]
        active = [record for record in records if not record.get("ended")]
        total_entries = sum(len(record.get("entrants", [])) for record in records)
        embed = discord.Embed(
            title="Painel de Sorteios do King XF",
            description=(
                "Inicie e gerencie sorteios neste painel privado. Os membros participam pelo botão, "
                "e os vencedores são escolhidos automaticamente quando o sorteio termina."
            ),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Sorteios ativos", value=str(len(active)), inline=True)
        embed.add_field(name="Sorteios encerrados", value=str(len(records) - len(active)), inline=True)
        embed.add_field(name="Total de participações", value=str(total_entries), inline=True)
        embed.set_footer(text="Use os botões abaixo para gerenciar os sorteios.")
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    async def enter_giveaway(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message(
                "Giveaway entries are only available inside a server.", ephemeral=True
            )
            return
        record = self.data.get("giveaways", {}).get(str(interaction.message.id))
        if (
            not record
            or int(record.get("guild_id", 0)) != interaction.guild.id
            or record.get("ended")
            or float(record.get("end_at", 0)) <= datetime.now(timezone.utc).timestamp()
        ):
            await interaction.response.send_message(
                "This giveaway has ended or is no longer available.", ephemeral=True
            )
            return
        entrants: list[int] = record.setdefault("entrants", [])
        user_id = interaction.user.id
        if user_id in entrants:
            await interaction.response.send_message(
                "You are already entered in this giveaway.", ephemeral=True
            )
            return
        entrants.append(user_id)
        self.save()
        await interaction.response.edit_message(
            embed=giveaway_embed(record), view=GiveawayJoinView(self)
        )

    async def finish_giveaway(self, message_id: str, *, expected_guild_id: int | None = None) -> str:
        record = self.data.get("giveaways", {}).get(message_id)
        if not record:
            return "I could not find a giveaway with that message ID."
        if expected_guild_id is not None and int(record.get("guild_id", 0)) != expected_guild_id:
            return "That giveaway belongs to a different server."
        if record.get("ended"):
            return "That giveaway has already ended. Use Reroll Winners if needed."
        entrants = list(dict.fromkeys(int(user_id) for user_id in record.get("entrants", [])))
        winner_count = max(1, int(record.get("winner_count", 1)))
        winners = random.sample(entrants, min(winner_count, len(entrants))) if entrants else []
        record["entrants"] = entrants
        record["winners"] = winners
        record["ended"] = True
        record["ended_at"] = datetime.now(timezone.utc).isoformat()
        self.save()

        guild = self.bot.get_guild(int(record.get("guild_id", 0)))
        channel = guild.get_channel(int(record.get("channel_id", 0))) if guild else None
        message = None
        if isinstance(channel, discord.TextChannel):
            try:
                message = await channel.fetch_message(int(record.get("message_id", message_id)))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = None
        if message is not None:
            winner_text = (
                "🎉 Congratulations " + ", ".join(f"<@{user_id}>" for user_id in winners) + "!"
                if winners
                else "No valid entries were submitted."
            )
            try:
                await message.edit(
                    content=winner_text,
                    embed=giveaway_embed(record, ended=True),
                    view=None,
                    allowed_mentions=discord.AllowedMentions(users=True, everyone=False, roles=False),
                )
            except discord.HTTPException:
                pass
        if winners:
            return "Giveaway ended. Winner(s): " + ", ".join(f"<@{user_id}>" for user_id in winners)
        return "Giveaway ended with no entries."

    async def reroll_giveaway(self, message_id: str, guild_id: int) -> str:
        record = self.data.get("giveaways", {}).get(message_id)
        if not record or int(record.get("guild_id", 0)) != guild_id:
            return "I could not find that giveaway in this server."
        if not record.get("ended"):
            return "End the giveaway before rerolling its winner(s)."
        previous = set(
            int(user_id)
            for user_id in record.get(
                "rerolled_winner_history", record.get("winners", [])
            )
        )
        eligible = [
            int(user_id)
            for user_id in record.get("entrants", [])
            if int(user_id) not in previous
        ]
        if not eligible:
            return "There are no remaining entrants to reroll."
        count = min(int(record.get("winner_count", 1)), len(eligible))
        winners = random.sample(eligible, count)
        record["rerolled_winner_history"] = sorted(previous | set(winners))
        record["winners"] = winners
        record["rerolled_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(int(record.get("channel_id", 0))) if guild else None
        if isinstance(channel, discord.TextChannel):
            try:
                message = await channel.fetch_message(int(record.get("message_id", message_id)))
                await message.edit(
                    content="🔁 New winner(s): " + ", ".join(f"<@{user_id}>" for user_id in winners),
                    embed=giveaway_embed(record, ended=True),
                    allowed_mentions=discord.AllowedMentions(users=True, everyone=False, roles=False),
                )
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        return "Winner(s) rerolled: " + ", ".join(f"<@{user_id}>" for user_id in winners)

    async def expiration_worker(self) -> None:
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            now = datetime.now(timezone.utc).timestamp()
            expired = [
                message_id
                for message_id, record in self.data.get("giveaways", {}).items()
                if not record.get("ended") and float(record.get("end_at", 0)) <= now
            ]
            for message_id in expired:
                try:
                    await self.finish_giveaway(message_id)
                except (discord.HTTPException, ValueError, KeyError):
                    continue
            await asyncio.sleep(15)

    @app_commands.command(name="giveawaydashboard", description="Abrir o painel de gerenciamento de sorteios.")
    async def giveaway_dashboard(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_giveaways(interaction):
            await interaction.response.send_message(
                "This dashboard is available to server managers only.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild),
            view=GiveawayDashboardView(self, interaction.guild_id),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GiveawayCog(bot))
