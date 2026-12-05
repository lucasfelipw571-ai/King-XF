"""Sorteios de moedas integrados à economia King XF (auditoria + correção).

Usa exclusivamente EconomyCog.account/add_coins/config/save + EconomyCog.data
(economy_data.json). Não cria segunda carteira, não mexe em economy_system.py
nem bot.py, não remove comandos. Não modifica outros sistemas.

Requisitos cobertos:
1. Recuperação de pagamentos após reinicialização (ended + !paid recuperado).
2. Idempotência real: event_id persistente + completed_payment_events.
3. Reroll substitui vencedor pagando só a cota substituída; não re-paga outros;
   não reusa vencedores; não permite múltiplas cotas; sem elegíveis => erro.
4. Um único asyncio.Lock por sorteio para todas as operações + revalidação.
5. Rollback completo: snapshot deepcopy restaura saldos, contas criadas,
   históricos, total pago, estado do evento e `paid`.
6. Falha (economia/servidor/save) => não concluído, `pending`, retry seguro,
   não anuncia entregue.
"""

from __future__ import annotations

import asyncio
import random
import re
import time
import uuid
from copy import deepcopy
from typing import Any, Callable, Optional

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import is_server_manager
from economy_system import MAX_BALANCE

MAX_SORTEIO_SECONDS = 30 * 24 * 60 * 60


def duration_seconds(value: str) -> Optional[int]:
    match = re.fullmatch(r"([1-9][0-9]*)([mhd])", value.strip().lower())
    if not match:
        return None
    amount = int(match.group(1))
    multiplier = {"m": 60, "h": 3600, "d": 86400}[match.group(2)]
    seconds = amount * multiplier
    if seconds < 60 or seconds > MAX_SORTEIO_SECONDS:
        return None
    return seconds


def split_prize(prize: int, count: int) -> list[int]:
    """Divisão determinística; resto para os primeiros. count>=1."""
    if count <= 0:
        return []
    base = prize // count
    remainder = prize % count
    return [base + (1 if i < remainder else 0) for i in range(count)]


def _apply_extra(record: dict[str, Any], extra_op: Optional[dict[str, Any]]) -> None:
    """Pure application of a persisted operation onto a record (no in-memory closure)."""
    if not extra_op:
        return
    kind = extra_op.get("kind")
    if kind == "initial":
        event_id = extra_op.get("event_id")
        record["paid"] = True
        record["winners_history"] = record.get("winners_history", []) + [{
            "winners": list(extra_op.get("winners", [])),
            "event": "initial", "event_id": event_id, "at": time.time(),
        }]
    elif kind == "reroll":
        replaced = extra_op.get("replaced")
        new_winner = extra_op.get("new_winner")
        share = int(extra_op.get("share", 0))
        event_id = extra_op.get("event_id")
        winners = list(record.get("winners", []))
        # req 9: never append a new winner if `replaced` not found -> inconsistency, do not conclude payment
        if replaced not in winners:
            raise RuntimeError(f"reroll inconsistency: replaced {replaced} not in winners {winners}")
        winners[winners.index(replaced)] = new_winner
        record["winners"] = winners
        record["winners_history"] = record.get("winners_history", []) + [{
            "event": "reroll", "event_id": event_id, "replaced": replaced,
            "winner": new_winner, "share": share, "at": time.time(),
        }]
        if record.get("payment_events"):
            record["payment_events"][-1]["replaced"] = replaced
            record["payment_events"][-1]["replaced_by"] = new_winner


class SorteioJoinView(discord.ui.View):
    def __init__(self, cog: "SorteioCog") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Participar", emoji="🎉", style=discord.ButtonStyle.success,
        custom_id="kingxf:sorteio:enter",
    )
    async def enter(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.toggle_entry(interaction)


class SorteioCog(commands.Cog):
    sorteio = app_commands.Group(name="sorteio", description="Sorteios de moedas integrados à economia.")

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.worker_task: Optional[asyncio.Task] = None
        self._locks: dict[str, asyncio.Lock] = {}   # ONE lock per sorteio

    async def cog_load(self) -> None:
        self.bot.add_view(SorteioJoinView(self))
        self.worker_task = asyncio.create_task(self.expiration_worker())

    def cog_unload(self) -> None:
        if self.worker_task:
            self.worker_task.cancel()

    # ---------------- economy access ----------------
    @property
    def economy(self) -> Optional[commands.Cog]:
        return self.bot.get_cog("EconomyCog")

    def _data(self) -> dict[str, Any]:
        return self.economy.data if self.economy is not None else {}

    def _sorteios(self) -> dict[str, Any]:
        return self._data().setdefault("sorteios", {})

    def _save(self) -> None:
        if self.economy is not None:
            self.economy.save()

    def _admin_only(self, interaction: discord.Interaction) -> bool:
        return is_server_manager(interaction)

    def _coin_info(self, guild: Optional[discord.Guild]) -> tuple[str, str]:
        name, emoji = "coins", "🪙"
        if self.economy is not None and guild is not None:
            cfg = self.economy.config(guild.id)
            name = str(cfg.get("coin_name", "coins"))
            emoji = str(cfg.get("coin_emoji", "🪙"))
        return name, emoji

    # ---------------- locks ----------------
    def _lock_for(self, mid: str) -> asyncio.Lock:
        lock = self._locks.get(mid)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[mid] = lock
        return lock

    # ---------------- atomic apply + rollback (req 4/5/6) ----------------
    def _atomic(self, fn: Callable[[dict[str, Any]], Any]) -> Any:
        """Snapshot whole economy.data; apply; economy.save(); rollback on any failure."""
        econ = self.economy
        if econ is None:
            raise RuntimeError("EconomyCog indisponível")
        snapshot = deepcopy(econ.data)
        try:
            result = fn(econ.data)
            if result == "__noop__":
                return result                     # already concluded; don't re-save
            econ.save()                           # atomic temp+replace; raises -> rollback
            return result
        except Exception:
            econ.data.clear()                     # req 5: no partial in-memory
            econ.data.update(snapshot)            # restores balances, created accounts, histories, paid, event state
            raise

    # ---------------- payment events (req 1/2/5/6) ----------------
    def _event_done(self, record: dict[str, Any], event_id: str) -> bool:
        return event_id in record.setdefault("completed_payment_events", [])

    async def _execute_payment_event(
        self,
        mid: str,
        event_id: str,
        event_tag: str,
        payments: list[tuple[int, int]],
        guild: Optional[discord.Guild],
        extra_op: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Single payment event, idempotent + atomic. Returns result dict.

        result.kind in {already, paid, pending, unavailable}.
        Never marks completed before credit + persist confirmed.
        """
        econ = self.economy
        # req 6: economy/server unavailable -> pending, not concluded
        if econ is None or guild is None:
            record = self._sorteios().get(mid, {})
            record.setdefault("pending_payments", []).append({
                "event_id": event_id, "event_tag": event_tag,
                "payments": [[u, a] for u, a in payments], "at": time.time(),
                "extra_op": extra_op,
            })
            record["paid"] = False
            try:
                self._save()
            except Exception:
                pass
            return {"kind": "unavailable", "event_id": event_id}

        total_requested = sum(a for _, a in payments)
        details: list[dict[str, Any]] = []

        def work(data: dict[str, Any]) -> Any:
            sorteios = data.setdefault("sorteios", {})
            record = sorteios.get(mid)
            if record is None:
                raise RuntimeError("sorteio não encontrado")
            completed = record.setdefault("completed_payment_events", [])
            if event_id in completed:                 # req 2: idempotent
                return "__noop__"
            # (rechecked under lock + inside atomic)
            for uid, amount in payments:
                account = econ.account(guild.id, uid)
                granted = econ.add_coins(account, amount)     # respeita MAX_BALANCE
                details.append({
                    "user_id": uid, "requested": amount, "granted": granted,
                    "shortfall": amount - granted, "event": event_tag,
                    "event_id": event_id, "at": time.time(),
                })
            total_paid = sum(int(d["granted"]) for d in details)
            record.setdefault("payouts_history", []).extend(details)
            record["payouts_total"] = sum(
                int(d.get("granted", 0)) for d in record["payouts_history"]
            )
            record.setdefault("payment_events", []).append({
                "event_id": event_id, "event": event_tag, "state": "completed",
                "requested_total": total_requested, "paid_total": total_paid,
                "shortfall": total_requested - total_paid,
                "winners": [u for u, _ in payments], "at": time.time(),
            })
            completed.append(event_id)                     # mark concluded WITH credit, before atomic save
            _apply_extra(record, extra_op)                # req 3 persisted op, not in-memory closure
            # remove matching pending
            record["pending_payments"] = [
                p for p in record.get("pending_payments", []) if p.get("event_id") != event_id
            ]

        try:
            status = self._atomic(work)   # sync atomic apply+save+rollback in event loop
            if status == "__noop__":
                return {"kind": "already", "event_id": event_id}   # already concluded; not paid again
            return {"kind": "paid", "event_id": event_id, "details": list(details)}
        except Exception as exc:
            # req 5+6: rolled back; NOT concluded; pending; retry safe. Do not announce delivered.
            self._mark_pending(mid, event_id, event_tag, payments, str(exc), extra_op=extra_op)
            return {"kind": "pending", "event_id": event_id, "error": str(exc)[:200]}

    def _mark_pending(self, mid: str, event_id: str, event_tag: str,
                      payments: list[tuple[int, int]], error: str,
                      extra_op: Optional[dict[str, Any]] = None) -> None:
        record = self._sorteios().get(mid)
        if record is None:
            return
        # only runs if NOT concluded; pending recorded; attempt separate save
        if event_id in record.get("completed_payment_events", []):
            return
        record.setdefault("pending_payments", [])
        if not any(p.get("event_id") == event_id for p in record["pending_payments"]):
            record["pending_payments"].append({
                "event_id": event_id, "event_tag": event_tag,
                "payments": [[u, a] for u, a in payments], "at": time.time(),
                "last_error": error,
                "extra_op": extra_op,
            })
        record["paid"] = record.get("paid", False) and event_id in record.get("completed_payment_events", [])
        try:
            self._save()   # best effort persist pending; not concluded
        except Exception:
            pass

    # ---------------- embed ----------------
    def sorteio_embed(self, record: dict[str, Any], *, ended: bool = False) -> discord.Embed:
        guild = self.bot.get_guild(int(record.get("guild_id", 0)))
        creator = guild.get_member(int(record.get("creator_id", 0))) if guild else None
        prize = int(record.get("prize", 0))
        coin_name, coin_emoji = self._coin_info(guild)
        entrants = record.get("entrants", [])
        if ended:
            embed = discord.Embed(title="🏁 Sorteio Encerrado",
                                  description=str(record.get("description", "Sorteio de moedas")),
                                  color=discord.Color.dark_grey())
            winners = record.get("winners", [])
            embed.add_field(name="Vencedor(es)",
                            value=", ".join(f"<@{u}>" for u in winners) if winners else "Sem participações válidas.",
                            inline=False)
            embed.add_field(name="Prêmio", value=f"{coin_emoji} {prize:,} {coin_name}", inline=True)
            embed.add_field(name="Participantes", value=str(len(entrants)), inline=True)
            embed.add_field(name="Pago (real)", value=f"{coin_emoji} {int(record.get('payouts_total', 0)):,}", inline=True)
        else:
            end_ts = int(float(record.get("end_at", 0)))
            embed = discord.Embed(title="🎉 Sorteio de Moedas",
                                  description=str(record.get("description", "Participe para ganhar moedas!")),
                                  color=discord.Color.gold())
            embed.add_field(name="Prêmio", value=f"{coin_emoji} {prize:,} {coin_name}", inline=True)
            embed.add_field(name="Vencedores", value=str(int(record.get("winner_count", 1))), inline=True)
            embed.add_field(name="Participantes", value=str(len(entrants)), inline=True)
            embed.add_field(name="Criador", value=creator.mention if creator else "Desconhecido", inline=True)
            embed.add_field(name="Termina", value=f"<t:{end_ts}:F> (<t:{end_ts}:R>)", inline=False)
            embed.add_field(name="Participar", value="Clique no botão 🎉 abaixo para entrar ou sair.", inline=False)
        embed.set_footer(text="King XF • Sorteios de Moedas")
        return embed

    # ---------------- participation ----------------
    async def toggle_entry(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True)
            return
        mid = str(interaction.message.id)
        async with self._lock_for(mid):
            record = self._sorteios().get(mid)
            if not record or int(record.get("guild_id", 0)) != interaction.guild.id:
                await interaction.response.send_message("Sorteio não encontrado.", ephemeral=True)
                return
            if record.get("ended"):
                await interaction.response.send_message("Este sorteio já foi encerrado.", ephemeral=True)
                return
            if float(record.get("end_at", 0)) <= time.time():
                await interaction.response.send_message("Este sorteio já expirou.", ephemeral=True)
                return
            if interaction.user.bot:
                await interaction.response.send_message("Bots não podem participar.", ephemeral=True)
                return
            entrants: list[int] = record.setdefault("entrants", [])
            uid = interaction.user.id
            if uid in entrants:
                entrants.remove(uid); self._save(); joined = False
            else:
                entrants.append(uid); self._save(); joined = True
            embed = self.sorteio_embed(record)
        await interaction.response.send_message(
            "Você participou!" if joined else "Você saiu.", ephemeral=True
        )
        try:
            await interaction.message.edit(embed=embed, view=SorteioJoinView(self))
        except (discord.Forbidden, discord.HTTPException):
            pass

    # ---------------- commands ----------------
    @sorteio.command(name="criar", description="Criar um sorteio de moedas.")
    @app_commands.describe(premio="Valor do prêmio em moedas", vencedores="Quantidade de vencedores",
                           duracao="Duração (exemplo: 24h, 1d, 30m)", descricao="Descrição do sorteio",
                           canal="Canal onde publicar o sorteio")
    async def sorteio_criar(self, interaction: discord.Interaction,
                            premio: app_commands.Range[int, 1, MAX_BALANCE],
                            vencedores: app_commands.Range[int, 1, 50],
                            duracao: str, descricao: str, canal: discord.TextChannel) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True); return
        if not self._admin_only(interaction):
            await interaction.response.send_message("Apenas gerentes podem criar sorteios.", ephemeral=True); return
        seconds = duration_seconds(duracao)
        if seconds is None:
            await interaction.response.send_message("Duração inválida. Use 1m a 30d.", ephemeral=True); return
        if self.economy is None:
            await interaction.response.send_message("Sistema de economia não carregado.", ephemeral=True); return
        record: dict[str, Any] = {
            "guild_id": interaction.guild.id, "channel_id": canal.id, "creator_id": interaction.user.id,
            "prize": premio, "winner_count": vencedores, "description": descricao.strip()[:200],
            "end_at": time.time() + seconds, "entrants": [], "winners": [], "payouts": {},
            "ended": False, "paid": False, "created_at": time.time(),
            "completed_payment_events": [], "pending_payments": [], "payouts_total": 0,
            "winners_history": [], "payouts_history": [], "payment_events": [],
            "allow_multiple_shares": False,   # req 3 config
        }
        try:
            message = await canal.send(embed=self.sorteio_embed(record), view=SorteioJoinView(self))
        except (discord.Forbidden, discord.HTTPException):
            await interaction.response.send_message("Não consigo enviar mensagens neste canal.", ephemeral=True); return
        mid = str(message.id)
        record["message_id"] = message.id
        async with self._lock_for(mid):
            self._sorteios()[mid] = record; self._save()
        coin_name, coin_emoji = self._coin_info(interaction.guild)
        await interaction.response.send_message(
            f"Sorteio criado em {canal.mention}. Prêmio: {coin_emoji} {premio:,} {coin_name}.", ephemeral=True)

    @sorteio.command(name="encerrar", description="Encerrar um sorteio manualmente.")
    @app_commands.describe(message_id="ID da mensagem do sorteio")
    async def sorteio_encerrar(self, interaction: discord.Interaction, message_id: str) -> None:
        if interaction.guild is None or not self._admin_only(interaction):
            await interaction.response.send_message("Apenas gerentes podem encerrar sorteios.", ephemeral=True); return
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.finish_sorteio(message_id, interaction.guild.id)
        await interaction.followup.send(result, ephemeral=True)

    @sorteio.command(name="cancelar", description="Cancelar um sorteio.")
    @app_commands.describe(message_id="ID da mensagem do sorteio")
    async def sorteio_cancelar(self, interaction: discord.Interaction, message_id: str) -> None:
        if interaction.guild is None or not self._admin_only(interaction):
            await interaction.response.send_message("Apenas gerentes podem cancelar sorteios.", ephemeral=True); return
        guild = interaction.guild
        async with self._lock_for(message_id):
            record = self._sorteios().get(message_id)
            if not record or int(record.get("guild_id", 0)) != guild.id:
                await interaction.response.send_message("Sorteio não encontrado.", ephemeral=True); return
            if record.get("ended"):
                await interaction.response.send_message("Este sorteio já foi encerrado.", ephemeral=True); return
            try:
                self._atomic(lambda data: (data["sorteios"][message_id].update(
                    {"ended": True, "cancelled": True, "cancel_at": time.time()})))
            except Exception:
                await interaction.response.send_message("Falha ao cancelar; nada foi pago.", ephemeral=True); return
            record = self._sorteios().get(message_id, record)
            embed = self.sorteio_embed(record, ended=True)
            channel_id = int(record["channel_id"])
        try:
            channel = guild.get_channel(channel_id)
            if channel:
                msg = await channel.fetch_message(int(message_id))
                await msg.edit(embed=embed, view=None)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass
        await interaction.response.send_message("Sorteio cancelado. Nada foi pago.", ephemeral=True)

    @sorteio.command(name="participantes", description="Ver participantes de um sorteio.")
    @app_commands.describe(message_id="ID da mensagem do sorteio")
    async def sorteio_participantes(self, interaction: discord.Interaction, message_id: str) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True); return
        record = self._sorteios().get(message_id)
        if not record or int(record.get("guild_id", 0)) != interaction.guild.id:
            await interaction.response.send_message("Sorteio não encontrado.", ephemeral=True); return
        entrants = record.get("entrants", [])
        embed = discord.Embed(title="Participantes do Sorteio", color=discord.Color.blurple())
        if not entrants:
            embed.description = "Nenhum participante ainda."
        else:
            lines = [f"• {(interaction.guild.get_member(u).mention if interaction.guild.get_member(u) else f'`{u}`')}"
                     for u in entrants[:50]]
            embed.description = "\n".join(lines)
            if len(entrants) > 50: embed.description += f"\n…e mais {len(entrants)-50}."
        embed.add_field(name="Total", value=str(len(entrants)), inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @sorteio.command(name="ativo", description="Listar sorteios ativos.")
    async def sorteio_ativo(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True); return
        records = [r for r in self._sorteios().values()
                   if int(r.get("guild_id", 0)) == interaction.guild.id and not r.get("ended")]
        embed = discord.Embed(title="Sorteios Ativos", color=discord.Color.gold())
        if not records:
            embed.description = "Nenhum sorteio ativo."
        else:
            for r in sorted(records, key=lambda x: float(x.get("end_at", 0)))[:25]:
                channel = interaction.guild.get_channel(int(r.get("channel_id", 0)))
                ch = channel.mention if channel else f"Canal {r.get('channel_id')}"
                jump = f"https://discord.com/channels/{interaction.guild.id}/{r.get('channel_id')}/{r.get('message_id')}"
                embed.add_field(name=str(r.get("description", "Sorteio"))[:256],
                                value=f"[Abrir]({jump}) • {ch}\nPrêmio: {r.get('prize',0):,} • "
                                      f"Participantes: {len(r.get('entrants',[]))} • Termina <t:{int(float(r.get('end_at',0)))}:R>",
                                inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @sorteio.command(name="reroll", description="Sortear um novo vencedor (substitui só a cota).")
    @app_commands.describe(message_id="ID da mensagem do sorteio encerrado")
    async def sorteio_reroll(self, interaction: discord.Interaction, message_id: str) -> None:
        if interaction.guild is None or not self._admin_only(interaction):
            await interaction.response.send_message("Apenas gerentes podem fazer reroll.", ephemeral=True); return
        result = await self._reroll(message_id, interaction.guild)
        await interaction.response.send_message(result, ephemeral=True)

    # ---------------- finish (recoverable + idempotent + locked) ----------------
    async def finish_sorteio(self, message_id: str, guild_id: int) -> str:
        async with self._lock_for(message_id):                 # req 4 same lock
            return await self._finish_locked(message_id, guild_id)
        
    async def _finish_locked(self, message_id: str, guild_id: int) -> str:
        record = self._sorteios().get(message_id)
        if not record: return "Sorteio não encontrado."
        if int(record.get("guild_id", 0)) != guild_id: return "Este sorteio pertence a outro servidor."

        if record.get("cancelled"):
            return "Este sorteio foi cancelado."
        # already ended? then only ensure payment (recovery) without reselecting winners
        if record.get("ended") and not record.get("cancelled"):
            return await self._pay_initial(message_id, record, self.bot.get_guild(guild_id))
        if record.get("ended"):
            return "Este sorteio já foi encerrado."

        # mark ended WITHOUT paying yet; persist; recovery picks up (req 1)
        entrants = list(dict.fromkeys(int(u) for u in record.get("entrants", [])))
        winner_count = max(1, int(record.get("winner_count", 1)))
        winners = random.sample(entrants, min(winner_count, len(entrants))) if entrants else []

        def mark(data: dict[str, Any]) -> None:
            rec = data["sorteios"][message_id]
            rec["winners"] = winners; rec["ended"] = True; rec["ended_at"] = time.time(); rec["paid"] = False
        try:
            self._atomic(mark)      # save ended before paying
        except Exception:
            return "Falha ao encerrar; nada foi pago."

        record = self._sorteios().get(message_id, record)
        paid_result = await self._pay_initial(message_id, record, self.bot.get_guild(guild_id))

        # edit message
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(int(record["channel_id"])) if guild else None
        message = None
        if isinstance(channel, discord.TextChannel):
            try: message = await channel.fetch_message(int(message_id))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException): message = None
        winner_text = ("🎉 Parabéns " + ", ".join(f"<@{u}>" for u in winners) + "!") if winners else "Sem participações válidas."
        if message is not None:
            try:
                await message.edit(content=winner_text, embed=self.sorteio_embed(record, ended=True),
                                   view=None, allowed_mentions=discord.AllowedMentions(users=True, everyone=False, roles=False))
            except discord.HTTPException: pass
        return paid_result + (" " + winner_text if winners else "")

    async def _pay_initial(self, mid: str, record: dict[str, Any], guild: Optional[discord.Guild]) -> str:
        event_id = f"{mid}:initial"
        if self._event_done(record, event_id):
            return "Sorteio encerrado. Prêmio já entregue (idempotente)."
        winners = list(record.get("winners", []))
        prize = int(record.get("prize", 0))
        shares = split_prize(prize, len(winners)) if winners else []
        payments = list(zip(winners, shares))
        if not payments:
            # no participants: mark paid (nothing to credit) idempotently
            try:
                self._atomic(lambda data: (
                    data["sorteios"][mid].update({"paid": True}),
                    data["sorteios"][mid].setdefault("completed_payment_events", []).append(event_id)))
            except Exception:
                pass
            return "Sorteio encerrado sem participantes."

        extra_op = {"kind": "initial", "winners": list(winners), "event_id": event_id}
        res = await self._execute_payment_event(mid, event_id, "initial", payments, guild, extra_op=extra_op)
        return self._announce(res)

    # ---------------- reroll (req 3) ----------------
    async def _reroll(self, message_id: str, guild: discord.Guild) -> str:
        async with self._lock_for(message_id):                 # req 4 same lock
            record = self._sorteios().get(message_id)
            if not record or int(record.get("guild_id", 0)) != guild.id:
                return "Sorteio não encontrado."
            if not record.get("ended"):
                return "Encerre o sorteio antes de fazer reroll."
            if record.get("cancelled"):
                return "Sorteio cancelado; não é possível reroll."

            # req 4: reroll only AFTER initial payment concluded + no pending
            if not self._event_done(record, f"{message_id}:initial"):
                return "Pagamento inicial ainda não concluído; aguarde."
            if not record.get("paid"):
                return "Pagamento inicial pendente; aguarde."
            if record.get("pending_payments"):
                return "Há pagamentos pendentes; aguarde."

            entrants = list(dict.fromkeys(int(u) for u in record.get("entrants", [])))
            # req 5: consider ALL previously paid/winning users, even granted==0; full winner history + substitutions
            paid_users: set[int] = set()
            for d in record.get("payouts_history", []):
                paid_users.add(int(d["user_id"]))
            for wh in record.get("winners_history", []):
                for u in wh.get("winners", []):
                    paid_users.add(int(u))
                if wh.get("winner") is not None:
                    paid_users.add(int(wh["winner"]))
                if wh.get("replaced") is not None:
                    paid_users.add(int(wh["replaced"]))
            if not record.get("allow_multiple_shares", False):
                paid_users |= {int(u) for u in record.get("winners", [])}
            eligible = [u for u in entrants if u not in paid_users]
            if not eligible:
                return "Sem participantes elegíveis para outro reroll."

            current = [int(u) for u in record.get("winners", [])]
            paid_current = [u for u in current if u in paid_users] or current
            already_replaced = {int(d.get("replaced", -1)) for d in record.get("payment_events", []) if d.get("event") == "reroll"}
            replace_candidates = [u for u in paid_current if u not in already_replaced]
            if not replace_candidates:
                return "Sem participantes elegíveis para outro reroll."
            replaced = replace_candidates[0]

            prize = int(record.get("prize", 0))
            original_count = max(1, int(record.get("winner_count", 1)))
            shares = split_prize(prize, original_count)
            idx = current.index(replaced) if replaced in current else 0
            share = shares[idx] if idx < len(shares) else (shares[-1] if shares else 0)

            new_winner = random.choice(eligible)
            event_id = f"{message_id}:reroll:{replaced}:{new_winner}"
            extra_op = {
                "kind": "reroll", "replaced": replaced, "new_winner": new_winner,
                "share": share, "event_id": event_id, "message_id": message_id,
                "original_count": original_count, "payments": [[new_winner, share]],
                "state": "pending",
            }
            # req 3: persist COMPLETE op before paying; recoverable after restart; no in-memory callback
            self._persist_pending_op(message_id, event_id, "reroll", [(new_winner, share)], extra_op)

            res = await self._execute_payment_event(
                message_id, event_id, "reroll", [(new_winner, share)], guild, extra_op=extra_op)
            if res["kind"] == "already":
                return "Reroll já processado."  # idempotent
            if res["kind"] in ("pending", "unavailable"):
                return f"Reroll registrado como pendente; nada pago ainda. ({res.get('error','')})".strip()
            return (f"Novo vencedor: <@{new_winner}> (substituiu <@{replaced}>). "
                    f"Cota paga: {share:,}. Demais vencedores não re-pagos.")

    def _announce(self, res: dict[str, Any]) -> str:
        kind = res["kind"]
        if kind == "already": return "Sorteio encerrado. Prêmio já entregue (idempotente)."
        if kind in ("pending", "unavailable"):
            return f"Sorteio encerrado, pagamento PENDENTE (nada anunciado como entregue). {res.get('error','')}".strip()
        details = res.get("details", [])
        if not details: return "Sorteio encerrado."
        lines = []
        for d in details:
            g = int(d["granted"]); r = int(d["requested"])
            note = f" (pedido {r:,}, limite MAX_BALANCE cortou {r-g:,})" if g < r else ""
            lines.append(f"<@{d['user_id']}> recebeu {g:,}{note}")
        return "Sorteio encerrado. Prêmio entregue (valor real): " + "; ".join(lines)

    # ---------------- expiration worker + recovery (req 1) ----------------
    async def expiration_worker(self) -> None:
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            now = time.time()
            snapshot = list(self._sorteios().items())
            # expired not ended + RECOVER ended-but-unpaid + pending
            todo = [
                mid for mid, r in snapshot
                if (not r.get("ended") and float(r.get("end_at", 0)) <= now)
                or (r.get("ended") and not r.get("cancelled") and not r.get("paid"))
                or (r.get("ended") and not r.get("cancelled") and r.get("pending_payments"))
            ]
            for mid in todo:
                record = self._sorteios().get(mid)
                if not record: continue
                gid = int(record.get("guild_id", 0))
                try:
                    if not record.get("ended"):
                        await self.finish_sorteio(mid, gid)
                    else:
                        async with self._lock_for(mid):
                            rec = self._sorteios().get(mid)
                            if rec and not rec.get("cancelled"):
                                await self._pay_initial(mid, rec, self.bot.get_guild(gid))
                                await self._retry_pending(mid, rec, self.bot.get_guild(gid))
                except Exception:
                    continue
            await asyncio.sleep(15)

    def _persist_pending_op(self, mid: str, event_id: str, event_tag: str,
                            payments: list[tuple[int, int]], extra_op: dict[str, Any]) -> None:
        record = self._sorteios().get(mid)
        if record is None:
            return
        if event_id in record.get("completed_payment_events", []):
            return
        record.setdefault("pending_payments", [])
        if any(p.get("event_id") == event_id for p in record["pending_payments"]):
            return
        record["pending_payments"].append({
            "event_id": event_id, "event_tag": event_tag,
            "payments": [[u, a] for u, a in payments], "at": time.time(),
            "extra_op": extra_op,
        })
        try:
            self._save()
        except Exception:
            pass

    async def _retry_pending(self, mid: str, record: dict[str, Any], guild: Optional[discord.Guild]) -> None:
        for p in list(record.get("pending_payments", [])):
            event_id = p["event_id"]
            if event_id in record.get("completed_payment_events", []):
                continue
            payments = [(int(u), int(a)) for u, a in p.get("payments", [])]
            event_tag = p.get("event_tag", "retry")
            try:
                await self._execute_payment_event(
                    mid, event_id, event_tag, payments, guild, extra_op=p.get("extra_op"))
            except Exception:
                continue


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SorteioCog(bot))
