"""Giveaway system for King XF: interactive creation, persistence, and auto rewards."""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core.i18n import add_language_button, is_server_manager
from economy_system import coin_label

DATA_FILE = Path(__file__).resolve().parent / "giveaway_data.json"
CHECK_INTERVAL_SECONDS = 20
MAX_WINNERS = 25
MAX_DURATION_SECONDS = 60 * 60 * 24 * 30  # 30 days
MIN_DURATION_SECONDS = 30


def _now_ts() -> int:
    return int(time.time())


def load_store() -> dict[str, Any]:
    if not DATA_FILE.exists():
        return {"giveaways": {}}
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"giveaways": {}}
    if not isinstance(data, dict):
        return {"giveaways": {}}
    data.setdefault("giveaways", {})
    if not isinstance(data["giveaways"], dict):
        data["giveaways"] = {}
    return data


def save_store(data: dict[str, Any]) -> None:
    tmp = DATA_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def parse_duration(text: str) -> int:
    raw = (text or "").strip().lower().replace(" ", "")
    if not raw:
        raise ValueError("empty")
    pattern = re.compile(r"(?:(\d+)\s*d)?(?:(\d+)\s*h)?(?:(\d+)\s*m)?(?:(\d+)\s*s)?$")
    match = pattern.fullmatch(raw)
    if not match:
        if raw.isdigit():
            return int(raw) * 60
        raise ValueError("invalid format")
    days, hours, minutes, seconds = (int(group) if group else 0 for group in match.groups())
    total = days * 86400 + hours * 3600 + minutes * 60 + seconds
    if total <= 0:
        if raw.isdigit():
            return int(raw) * 60
        raise ValueError("zero")
    return total


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    parts: list[str] = []
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs and not parts:
        parts.append(f"{secs}s")
    return " ".join(parts) if parts else "0s"


def parse_positive_int(text: str, *, field_name: str, min_value: int = 1, max_value: int | None = None) -> int:
    raw = (text or "").strip()
    if not raw.isdigit():
        raise ValueError(f"{field_name} deve ser um número inteiro válido.")
    value = int(raw)
    if value < min_value:
        raise ValueError(f"{field_name} deve ser no mínimo {min_value}.")
    if max_value is not None and value > max_value:
        raise ValueError(f"{field_name} deve ser no máximo {max_value}.")
    return value


def parse_bool_pt(text: str) -> bool | None:
    raw = (text or "").strip().casefold()
    if raw in {"sim", "s", "yes", "y", "true", "1"}:
        return True
    if raw in {"nao", "não", "n", "no", "false", "0"}:
        return False
    return None


ROLE_BONUS_MAX_PER_ROLE = 100
ROLE_BONUS_MAX_TOTAL = 200
ROLE_BONUS_MAX_ROLES = 25


def parse_role_bonus_entries(text: str) -> dict[int, int]:
    """Parse lines like '<@&123> 2', '123456789:2', '123456789 2'.
    Empty/limpar/nenhum clears config. Returns {role_id: extra_entries}.
    """
    raw = (text or "").strip()
    if not raw:
        return {}
    low = raw.casefold()
    if low in {"limpar", "clear", "none", "nenhum", "nenhuma", "0", "sem"}:
        return {}

    entries: dict[int, int] = {}
    tokens = re.split(r"[\n,;]+", raw)
    for token in tokens:
        part = token.strip()
        if not part:
            continue
        m = re.match(r"^<@&(?P<id>\d+)>\s*[:=xX\s-]*\s*(?P<n>\d+)$", part)
        if not m:
            m = re.match(r"^(?P<id>\d+)\s*[:=xX\s-]+\s*(?P<n>\d+)$", part)
        if not m:
            nums = re.findall(r"\d+", part)
            if len(nums) == 2:
                role_id = int(nums[0])
                amount = int(nums[1])
            else:
                raise ValueError(
                    f"Linha inválida: '{part}'. Use o formato `ID_DO_CARGO entradas` (ex.: `123456789012345678 2`)."
                )
        else:
            role_id = int(m.group("id"))
            amount = int(m.group("n"))

        if role_id <= 0:
            raise ValueError("ID de cargo inválido.")
        if amount < 1 or amount > ROLE_BONUS_MAX_PER_ROLE:
            raise ValueError(f"Entradas extras por cargo devem ser entre 1 e {ROLE_BONUS_MAX_PER_ROLE}.")
        entries[role_id] = amount
        if len(entries) > ROLE_BONUS_MAX_ROLES:
            raise ValueError(f"Máximo de {ROLE_BONUS_MAX_ROLES} cargos configurados.")
    return entries


def normalize_role_bonus_entries(raw: Any) -> dict[int, int]:
    """Normalize stored role bonus entries from payload (dict with str/int keys)."""
    if not isinstance(raw, dict):
        return {}
    out: dict[int, int] = {}
    for k, v in raw.items():
        try:
            role_id = int(k)
            amount = int(v)
        except Exception:
            continue
        if role_id <= 0 or amount < 1:
            continue
        out[role_id] = min(amount, ROLE_BONUS_MAX_PER_ROLE)
        if len(out) >= ROLE_BONUS_MAX_ROLES:
            break
    return out


def format_role_bonus_entries(entries: dict[int, int] | None, *, guild: discord.Guild | None = None) -> str:
    data = normalize_role_bonus_entries(entries or {})
    if not data:
        return "Nenhum (1 entrada por participante)."
    parts: list[str] = []
    for role_id, extra in data.items():
        role_obj = guild.get_role(role_id) if guild is not None else None
        role_label = role_obj.mention if role_obj is not None else f"<@&{role_id}>"
        parts.append(f"{role_label}: +{extra}")
    text = ", ".join(parts)
    if len(text) > 900:
        text = text[:897] + "..."
    return text


def _looks_like_image_url(url: str) -> bool:
    u = (url or "").strip().lower()
    if not (u.startswith("http://") or u.startswith("https://")):
        return False
    # accept common image extensions or discord CDN attachments (often have query params)
    base = u.split("?", 1)[0]
    if base.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
        return True
    # discord media/cdn links are acceptable as proof urls even without extension
    if "cdn.discordapp.com" in u or "media.discordapp.net" in u:
        return True
    return False

def _safe_mentions(users: list[int], *, limit: int = 30) -> str:
    if not users:
        return "Ninguém."
    mentions = [f"<@{uid}>" for uid in users[:limit]]
    extra = len(users) - len(mentions)
    text = ", ".join(mentions)
    if extra > 0:
        text += f" e mais {extra}..."
    return text


@dataclass
class GiveawayDraft:
    guild_id: int
    channel_id: int
    host_id: int
    prize: str
    description: str
    winners_count: int
    duration_seconds: int
    coin_enabled: bool
    coin_amount: int = 0
    coin_winners: int = 0
    role_bonus_entries: dict[int, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "guild_id": self.guild_id,
            "channel_id": self.channel_id,
            "host_id": self.host_id,
            "prize": self.prize,
            "description": self.description,
            "winners_count": self.winners_count,
            "duration_seconds": self.duration_seconds,
            "coin_enabled": self.coin_enabled,
            "coin_amount": self.coin_amount,
            "coin_winners": self.coin_winners,
            "role_bonus_entries": {str(k): int(v) for k, v in (self.role_bonus_entries or {}).items()},
        }


class GiveawayStep1Modal(discord.ui.Modal, title="Criar sorteio • Etapa 1"):
    prize = discord.ui.TextInput(
        label="O que será sorteado? (Prêmio)",
        placeholder="Ex.: Nitro, Cargo VIP, 500 moedas...",
        min_length=2,
        max_length=120,
        required=True,
    )
    description = discord.ui.TextInput(
        label="Descrição do sorteio",
        style=discord.TextStyle.paragraph,
        placeholder="Explique as regras ou detalhes do sorteio.",
        min_length=0,
        max_length=1000,
        required=False,
    )
    winners = discord.ui.TextInput(
        label="Quantidade de ganhadores",
        placeholder="Ex.: 1",
        min_length=1,
        max_length=2,
        required=True,
        default="1",
    )
    duration = discord.ui.TextInput(
        label="Duração (ex: 10m, 2h, 1d, 1h30m)",
        placeholder="Ex.: 30m",
        min_length=1,
        max_length=20,
        required=True,
        default="10m",
    )
    coin_choice = discord.ui.TextInput(
        label="Sortear moeda do servidor? (Sim/Não)",
        placeholder="Digite Sim ou Não",
        min_length=2,
        max_length=3,
        required=True,
        default="Não",
    )

    def __init__(self, cog: "GiveawayCog", *, channel_id: int, draft: GiveawayDraft | None = None):
        super().__init__()
        self.cog = cog
        self.channel_id = channel_id
        if draft:
            self.prize.default = draft.prize
            self.description.default = draft.description
            self.winners.default = str(draft.winners_count)
            self.duration.default = format_duration(draft.duration_seconds)
            self.coin_choice.default = "Sim" if draft.coin_enabled else "Não"

    async def _reply(self, interaction: discord.Interaction, content: str, *, ephemeral: bool = True) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(content, ephemeral=ephemeral)
            else:
                await interaction.response.send_message(content, ephemeral=ephemeral)
        except Exception:
            pass

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            if interaction.guild is None:
                await self._reply(interaction, "❌ Use este comando dentro de um servidor.", ephemeral=True)
                return

            try:
                winners_count = parse_positive_int(str(self.winners), field_name="Quantidade de ganhadores", min_value=1, max_value=MAX_WINNERS)
            except ValueError as exc:
                await self._reply(interaction, f"❌ {exc}", ephemeral=True)
                return

            try:
                duration_seconds = parse_duration(str(self.duration))
            except ValueError:
                await self._reply(
                    interaction,
                    "❌ Duração inválida. Use formatos como `30s`, `10m`, `2h`, `1d` ou combinações como `1h30m`.",
                    ephemeral=True,
                )
                return

            if duration_seconds < MIN_DURATION_SECONDS:
                await self._reply(interaction, f"❌ A duração mínima é {MIN_DURATION_SECONDS} segundos.", ephemeral=True)
                return
            if duration_seconds > MAX_DURATION_SECONDS:
                await self._reply(interaction, "❌ A duração máxima é de 30 dias.", ephemeral=True)
                return

            coin_enabled = parse_bool_pt(str(self.coin_choice))
            if coin_enabled is None:
                await self._reply(interaction, "❌ Responda `Sim` ou `Não` no campo de moeda do servidor.", ephemeral=True)
                return

            draft = GiveawayDraft(
                guild_id=interaction.guild.id,
                channel_id=self.channel_id,
                host_id=interaction.user.id,
                prize=str(self.prize).strip(),
                description=str(self.description).strip(),
                winners_count=winners_count,
                duration_seconds=duration_seconds,
                coin_enabled=coin_enabled,
            )

            view = GiveawayDraftView(self.cog, draft)
            embed = view.build_embed(interaction)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
            try:
                view.message = await interaction.original_response()
            except Exception:
                view.message = None
        except Exception as exc:
            await self._reply(interaction, f"❌ Erro ao processar o formulário: {exc}", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await self._reply(interaction, f"❌ Erro no formulário de criação: {error}", ephemeral=True)


class GiveawayRoleBonusModal(discord.ui.Modal, title="Bônus por cargo (entradas extras)"):
    roles_input = discord.ui.TextInput(
        label="Cargos e entradas extras (1 por linha)",
        style=discord.TextStyle.paragraph,
        placeholder="Exemplos:\n123456789012345678 2\n<@&987654321098765432> 1\n\nUse 'limpar' para remover.",
        required=False,
        max_length=1000,
    )

    def __init__(self, cog: "GiveawayCog", draft: GiveawayDraft, parent_view: "GiveawayDraftView"):
        super().__init__()
        self.cog = cog
        self.draft = draft
        self.parent_view = parent_view
        current = normalize_role_bonus_entries(self.draft.role_bonus_entries or {})
        if current:
            lines = []
            for role_id, amount in current.items():
                lines.append(f"{role_id} {amount}")
            self.roles_input.default = "\n".join(lines)

    async def _reply(self, interaction: discord.Interaction, message: str, *, ephemeral: bool = True) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=ephemeral)
            else:
                await interaction.response.send_message(message, ephemeral=ephemeral)
        except Exception:
            pass

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed = parse_role_bonus_entries(str(self.roles_input))
        except ValueError as exc:
            await self._reply(interaction, f"❌ {exc}", ephemeral=True)
            return

        # Validate roles exist in guild (warn but keep valid ones)
        guild = interaction.guild
        missing: list[int] = []
        if guild is not None and parsed:
            valid: dict[int, int] = {}
            for role_id, amount in parsed.items():
                role = guild.get_role(role_id)
                if role is None:
                    missing.append(role_id)
                    continue
                valid[role_id] = amount
            parsed = valid

        self.draft.role_bonus_entries = parsed
        # Refresh dashboard embed
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True, thinking=False)
        except Exception:
            pass

        if self.parent_view.message:
            try:
                embed = self.parent_view.build_embed(interaction)
                await self.parent_view.message.edit(embed=embed, view=self.parent_view)
            except Exception:
                pass

        if not parsed and not missing:
            msg = "✅ Bônus por cargo removido. Todos os participantes terão 1 entrada."
        elif parsed and not missing:
            msg = f"✅ Bônus por cargo atualizado ({len(parsed)} cargo(s))."
        elif parsed and missing:
            msg = (
                f"⚠️ Bônus salvo para {len(parsed)} cargo(s), mas alguns IDs não foram encontrados neste servidor: "
                + ", ".join(str(x) for x in missing[:10])
            )
        else:
            msg = "❌ Nenhum cargo válido foi encontrado. Use IDs de cargos deste servidor."

        await self._reply(interaction, msg, ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await self._reply(interaction, f"❌ Erro ao configurar bônus por cargo: {error}", ephemeral=True)



class GiveawayJoinView(discord.ui.View):
    def __init__(self, cog: "GiveawayCog", *, count: int | None = None):
        super().__init__(timeout=None)
        self.cog = cog
        if count is not None:
            for child in self.children:
                if isinstance(child, discord.ui.Button) and child.custom_id == "kingxf:giveaway:join":
                    child.label = f"Participar ({count})"
                    break

    @discord.ui.button(label="Participar", emoji="\U0001f389", style=discord.ButtonStyle.primary, custom_id="kingxf:giveaway:join")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.handle_join(interaction)

    @discord.ui.button(label="Participantes", emoji="\U0001f465", style=discord.ButtonStyle.secondary, custom_id="kingxf:giveaway:participants")
    async def participants_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.handle_participants(interaction)


class GiveawayParticipantsView(discord.ui.View):
    def __init__(self, pages: list[discord.Embed]):
        super().__init__(timeout=180)
        self.pages = pages
        self.index = 0
        self._sync()

    def _sync(self) -> None:
        total = len(self.pages)
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "gw_participants_prev":
                    child.disabled = self.index <= 0
                elif child.custom_id == "gw_participants_next":
                    child.disabled = self.index >= total - 1
                elif child.custom_id == "gw_participants_page":
                    child.label = f"{self.index + 1}/{total}"

    async def _show(self, interaction: discord.Interaction) -> None:
        self._sync()
        try:
            await interaction.response.edit_message(embed=self.pages[self.index], view=self)
        except Exception:
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(embed=self.pages[self.index], view=self, ephemeral=True)
                else:
                    await interaction.response.send_message(embed=self.pages[self.index], view=self, ephemeral=True)
            except Exception:
                pass

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary, custom_id="gw_participants_prev")
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.index > 0:
            self.index -= 1
        await self._show(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.primary, custom_id="gw_participants_page", disabled=True)
    async def page_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._show(interaction)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary, custom_id="gw_participants_next")
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.index < len(self.pages) - 1:
            self.index += 1
        await self._show(interaction)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True


class GiveawayDeliveryModal(discord.ui.Modal, title="Confirmar entrega do prêmio"):
    note = discord.ui.TextInput(
        label="Observação da entrega",
        style=discord.TextStyle.paragraph,
        placeholder="Ex.: Entregue via DM / ticket / no chat. Inclua detalhes úteis.",
        required=True,
        max_length=500,
    )
    proof = discord.ui.TextInput(
        label="Comprovante (opcional)",
        placeholder="Cole um link (print/anexo) ou deixe em branco para enviar imagem no chat",
        required=False,
        max_length=300,
    )

    def __init__(self, cog: "GiveawayCog", *, giveaway_message_id: int):
        super().__init__()
        self.cog = cog
        self.giveaway_message_id = giveaway_message_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        note = str(self.note).strip()
        proof = str(self.proof).strip()
        image_url = proof if _looks_like_image_url(proof) else ""
        if image_url:
            await self.cog.handle_delivery_modal_submit(
                interaction,
                self.giveaway_message_id,
                note=note,
                proof_input=proof,
                image_url=image_url,
            )
            return
        await self.cog.start_delivery_proof_wait(interaction, self.giveaway_message_id, note=note, proof_input=proof)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(f"❌ Erro ao confirmar entrega: {error}", ephemeral=True)
            else:
                await interaction.response.send_message(f"❌ Erro ao confirmar entrega: {error}", ephemeral=True)
        except Exception:
            pass


class GiveawayDeliveryView(discord.ui.View):
    def __init__(self, cog: "GiveawayCog"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Já entregue", emoji="✅", style=discord.ButtonStyle.success, custom_id="kingxf:giveaway:delivery_confirm")
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.handle_delivery_button(interaction)

class GiveawayStep2Modal(discord.ui.Modal, title="Criar sorteio • Moedas do servidor"):
    coin_amount = discord.ui.TextInput(
        label="Moedas por ganhador",
        placeholder="Ex.: 500",
        min_length=1,
        max_length=10,
        required=True,
    )
    coin_winners = discord.ui.TextInput(
        label="Quantos ganhadores receberão moedas",
        placeholder="Ex.: 1",
        min_length=1,
        max_length=2,
        required=True,
        default="1",
    )

    def __init__(self, cog: "GiveawayCog", draft: GiveawayDraft, parent_view: "GiveawayDraftView"):
        super().__init__()
        self.cog = cog
        self.draft = draft
        self.parent_view = parent_view
        self.coin_winners.default = str(draft.winners_count)

    async def _reply(self, interaction: discord.Interaction, message: str, *, ephemeral: bool = True) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=ephemeral)
            else:
                await interaction.response.send_message(message, ephemeral=ephemeral)
        except Exception:
            pass

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            amount = parse_positive_int(str(self.coin_amount), field_name="Quantidade de moedas", min_value=1, max_value=1_000_000_000)
        except ValueError as exc:
            await self._reply(interaction, f"❌ {exc}", ephemeral=True)
            return
        try:
            winners = parse_positive_int(str(self.coin_winners), field_name="Ganhadores das moedas", min_value=1, max_value=MAX_WINNERS)
        except ValueError as exc:
            await self._reply(interaction, f"❌ {exc}", ephemeral=True)
            return

        self.draft.coin_amount = amount
        self.draft.coin_winners = winners
        # Publish directly after step 2
        try:
            await self.cog.publish_giveaway(interaction, self.draft, parent_view=self.parent_view)
        except Exception as exc:
            await self._reply(interaction, f"❌ Erro ao publicar sorteio: {exc}", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await self._reply(interaction, f"❌ Erro no formulário de moedas: {error}", ephemeral=True)


class GiveawayDraftView(discord.ui.View):
    def __init__(self, cog: "GiveawayCog", draft: GiveawayDraft):
        super().__init__(timeout=600)
        self.cog = cog
        self.draft = draft
        self.message: discord.Message | None = None
        self._sync_labels()

    def _sync_labels(self) -> None:
        # Mantém o rótulo claro conforme o fluxo escolhido na etapa 1.
        if self.draft.coin_enabled:
            self.next_button.label = "Próximo ➡️ (configurar moedas)"
            self.next_button.style = discord.ButtonStyle.success
        else:
            self.next_button.label = "Publicar sorteio ✅"
            self.next_button.style = discord.ButtonStyle.success

    def build_embed(self, interaction: discord.Interaction) -> discord.Embed:
        ends_at = _now_ts() + self.draft.duration_seconds
        embed = discord.Embed(
            title="🎛️ Dashboard de Sorteio (Rascunho)",
            description=(
                "Revise as configurações abaixo. "
                "Se estiver tudo certo, clique em **Próximo** para continuar."
            ),
            color=discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Prêmio", value=self.draft.prize or "—", inline=False)
        embed.add_field(name="Descrição", value=self.draft.description or "Sem descrição.", inline=False)
        embed.add_field(name="Ganhadores", value=str(self.draft.winners_count), inline=True)
        embed.add_field(name="Duração", value=f"{format_duration(self.draft.duration_seconds)} (<t:{ends_at}:R>)", inline=True)
        embed.add_field(name="Moeda do servidor", value="Sim" if self.draft.coin_enabled else "Não", inline=True)
        if self.draft.coin_enabled:
            coin_text = "Será configurado na próxima etapa." if self.draft.coin_amount <= 0 else f"{self.draft.coin_amount} por ganhador ({self.draft.coin_winners} ganhador(es))"
            embed.add_field(name="Recompensa em moedas", value=coin_text, inline=False)
        embed.set_footer(text="Este painel é visível só para você. Confirme para publicar.")
        if interaction.guild and interaction.guild.icon:
            embed.set_thumbnail(url=interaction.guild.icon.url)
        return embed


    @discord.ui.button(label="Editar", emoji="✏️", style=discord.ButtonStyle.secondary, row=0)
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await self._safe_reply(interaction, "❌ Você não tem permissão para editar este rascunho.", ephemeral=True)
            return
        await interaction.response.send_modal(GiveawayStep1Modal(self.cog, channel_id=self.draft.channel_id, draft=self.draft))

    @discord.ui.button(label="Bônus por cargo", emoji="🎭", style=discord.ButtonStyle.primary, row=0)
    async def role_bonus_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await self._safe_reply(interaction, "❌ Você não tem permissão para configurar este rascunho.", ephemeral=True)
            return
        await interaction.response.send_modal(GiveawayRoleBonusModal(self.cog, draft=self.draft, parent_view=self))

    @discord.ui.button(label="Próximo", emoji="➡️", style=discord.ButtonStyle.success, row=1)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await self._safe_reply(interaction, "❌ Você não tem permissão para continuar este rascunho.", ephemeral=True)
            return
        if self.draft.coin_enabled:
            # Passo extra para configurar valor de moedas por ganhador
            await interaction.response.send_modal(GiveawayStep2Modal(self.cog, draft=self.draft, parent_view=self))
            return
        # Sem moedas: publica direto
        await self.cog.publish_giveaway(interaction, self.draft, parent_view=self)

    @discord.ui.button(label="Cancelar", emoji="🛑", style=discord.ButtonStyle.danger, row=1)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await self._safe_reply(interaction, "❌ Você não tem permissão para cancelar este rascunho.", ephemeral=True)
            return
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        try:
            if interaction.response.is_done():
                await interaction.followup.send("🛑 Rascunho de sorteio cancelado.", ephemeral=True)
            else:
                await interaction.response.send_message("🛑 Rascunho de sorteio cancelado.", ephemeral=True)
        except Exception:
            pass
        try:
            if interaction.message:
                await interaction.message.edit(view=self)
        except Exception:
            pass
    async def _safe_reply(self, interaction: discord.Interaction, content: str = "", *, ephemeral: bool = True, embed: discord.Embed | None = None, view: discord.ui.View | None = None) -> None:
        await self._safe_interaction_reply(interaction, content=content, ephemeral=ephemeral, embed=embed, view=view)

    async def _safe_interaction_reply(
        self,
        interaction: discord.Interaction,
        content: str = "",
        *,
        ephemeral: bool = True,
        embed: discord.Embed | None = None,
        view: discord.ui.View | None = None,
    ) -> None:
        kwargs: dict[str, Any] = {"ephemeral": ephemeral}
        if content:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        if view is not None:
            kwargs["view"] = view
        if not kwargs.get("content") and embed is None and view is None:
            kwargs["content"] = "OK"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(**kwargs)
            else:
                await interaction.response.send_message(**kwargs)
        except Exception:
            # Fallbacks para não deixar a interação sem resposta.
            try:
                if interaction.response.is_done():
                    edit_kwargs = {k: v for k, v in kwargs.items() if k != "ephemeral"}
                    # edit_original_response precisa de pelo menos um campo; garante content quando só havia embed/view
                    if not edit_kwargs.get("content") and "embed" not in edit_kwargs and "view" not in edit_kwargs:
                        edit_kwargs["content"] = "OK"
                    await interaction.edit_original_response(**edit_kwargs)
                else:
                    await interaction.response.defer(ephemeral=ephemeral)
            except Exception:
                pass


class GiveawayCog(commands.Cog):
    """Gerencia sorteios interativos (/giveaway ...)."""

    giveaway = app_commands.Group(name="giveaway", description="Sistema de sorteios")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = self._load_data()
        self._pending_delivery_proofs: dict[tuple[int, int], dict[str, Any]] = {}
        self.giveaway_watchdog.start()

    def cog_unload(self) -> None:
        self.giveaway_watchdog.cancel()

    # -------- persistence --------
    def _load_data(self) -> dict[str, Any]:
        return load_store()

    def _save(self) -> None:
        save_store(self.data)

    def _get_giveaway(self, message_id: int) -> dict[str, Any] | None:
        gw = (self.data.get("giveaways") or {}).get(str(message_id))
        return gw if isinstance(gw, dict) else None

    def _set_giveaway(self, message_id: int, gw: dict[str, Any]) -> None:
        self.data.setdefault("giveaways", {})[str(message_id)] = gw
        self._save()

    def _remove_giveaway(self, message_id: int) -> None:
        (self.data.get("giveaways") or {}).pop(str(message_id), None)
        self._save()

    def _delivery_already_confirmed(self, gw: dict[str, Any]) -> bool:
        confirmation = gw.get("delivery_confirmation")
        return bool(gw.get("delivery_confirmed")) or isinstance(confirmation, dict)

    def _coin_config(self, guild_id: int) -> dict[str, Any]:
        economy = self.bot.get_cog("EconomyCog")
        if economy and hasattr(economy, "config"):
            try:
                return economy.config(guild_id)
            except Exception:
                pass
        return {"coin_name": "coins", "coin_emoji": "🪙"}

    def _build_active_embed(self, gw: dict[str, Any], *, guild: discord.Guild | None = None) -> discord.Embed:
        ends_at = int(gw.get("ends_at", _now_ts()))
        participants = gw.get("participants") or []
        count = len(participants) if isinstance(participants, list) else 0
        description = gw.get("description") or "Sem descrição."
        prize = gw.get("prize") or "Sorteio"
        embed = discord.Embed(
            title=f"🎉 GIVEAWAY: {prize}",
            description=description,
            color=discord.Color.gold(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Prêmio", value=str(prize), inline=False)
        embed.add_field(name="Ganhadores", value=str(gw.get("winners_count", 1)), inline=True)
        embed.add_field(name="Participantes", value=str(count), inline=True)
        embed.add_field(name="Termina", value=f"<t:{ends_at}:F>\n(<t:{ends_at}:R>)", inline=False)
        embed.add_field(name="Organizador", value=f"<@{int(gw.get('host_id', 0))}>", inline=True)
        role_bonus = normalize_role_bonus_entries(gw.get("role_bonus_entries"))
        if role_bonus:
            embed.add_field(
                name="Bônus por cargo (entradas extras)",
                value=format_role_bonus_entries(role_bonus, guild=guild),
                inline=False,
            )
        if gw.get("coin_enabled"):
            amount = int(gw.get("coin_amount", 0))
            coin_winners = int(gw.get("coin_winners", gw.get("winners_count", 1)))
            cfg = self._coin_config(int(gw.get("guild_id", 0)))
            per_winner = coin_label(cfg, amount)
            embed.add_field(
                name="Moedas do servidor",
                value=f"{per_winner} para cada ganhador de moedas ({coin_winners} ganhador(es))",
                inline=False,
            )
        embed.set_footer(text="Clique no botão para participar ou sair do sorteio.")
        if guild and guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        return embed

    def _build_ended_embed(self, gw: dict[str, Any], winners: list[int], *, guild: discord.Guild | None = None, note: str | None = None) -> discord.Embed:
        prize = gw.get("prize") or "Sorteio"
        description = gw.get("description") or "Sem descrição."
        embed = discord.Embed(
            title=f"🏁 SORTEIO ENCERRADO: {prize}",
            description=description,
            color=discord.Color.green() if winners else discord.Color.dark_grey(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Prêmio", value=str(prize), inline=False)
        embed.add_field(name="Ganhadores", value=_safe_mentions(winners), inline=False)
        embed.add_field(name="Organizador", value=f"<@{int(gw.get('host_id', 0))}>", inline=True)
        participants = gw.get("participants") or []
        count = len(participants) if isinstance(participants, list) else 0
        embed.add_field(name="Participantes", value=str(count), inline=True)
        role_bonus = normalize_role_bonus_entries(gw.get("role_bonus_entries"))
        if role_bonus:
            embed.add_field(
                name="B\u00f4nus por cargo (entradas extras)",
                value=format_role_bonus_entries(role_bonus, guild=guild),
                inline=False,
            )
        if gw.get("coin_enabled"):
            cfg = self._coin_config(int(gw.get("guild_id", 0)))
            amount = int(gw.get("coin_amount", 0))
            coin_winners = int(gw.get("coin_winners", gw.get("winners_count", 1)))
            embed.add_field(
                name="Moedas do servidor",
                value=f"{coin_label(cfg, amount)} por ganhador de moedas ({coin_winners} ganhador(es))",
                inline=False,
            )
        if note:
            embed.add_field(name="Status", value=note[:1024], inline=False)
        embed.set_footer(text="Sorteio finalizado.")
        if guild and guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        return embed

    def _normalize_participants(self, gw: dict[str, Any]) -> list[int]:
        participants = gw.get("participants")
        if not isinstance(participants, list):
            participants = []
        normalized: list[int] = []
        seen: set[int] = set()
        for raw in participants:
            try:
                pid = int(raw)
            except Exception:
                continue
            if pid <= 0 or pid in seen:
                continue
            seen.add(pid)
            normalized.append(pid)
        return normalized

    def _participant_entries_map(self, gw: dict[str, Any], *, guild: discord.Guild | None = None) -> dict[int, int]:
        """Return {user_id: entries}.
        - Source of truth for membership is participants list.
        - If role bonuses are configured and guild is available, entries are computed dynamically from current roles
          (consistent with "possui os cargos"), with stored values as fallback.
        - For legacy giveaways (no role bonus config / no guild), falls back to stored map then 1 entry.
        """
        participants = self._normalize_participants(gw)
        participants_set = set(participants)
        raw = gw.get("participant_entries")
        stored: dict[int, int] = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                try:
                    uid = int(k)
                    n = int(v)
                except Exception:
                    continue
                if uid <= 0 or n < 1:
                    continue
                stored[uid] = max(1, min(n, ROLE_BONUS_MAX_TOTAL))

        role_bonus = normalize_role_bonus_entries(gw.get("role_bonus_entries"))
        out: dict[int, int] = {}
        for uid in participants:
            if guild is not None and role_bonus:
                member = guild.get_member(uid)
                if member is not None:
                    out[uid] = self._calc_entries_for_member(gw, member)
                    continue
            # fallback: stored snapshot (if any) else 1
            out[uid] = max(1, min(int(stored.get(uid, 1)), ROLE_BONUS_MAX_TOTAL))

        # Keep any stored ids only when they are in participants (source of truth)
        if participants_set:
            out = {uid: n for uid, n in out.items() if uid in participants_set}
        return out

    def _calc_entries_for_member(self, gw: dict[str, Any], member: discord.abc.User | discord.Member) -> int:
        role_bonus = normalize_role_bonus_entries(gw.get("role_bonus_entries"))
        total = 1
        if not role_bonus:
            return 1
        member_role_ids = {int(r.id) for r in getattr(member, "roles", []) if getattr(r, "id", None) is not None}
        # Sum bonus entries for each configured role the member has. No double-counting because each role ID is unique.
        for role_id, extra in role_bonus.items():
            if role_id in member_role_ids:
                total += max(1, int(extra))
        return max(1, min(total, ROLE_BONUS_MAX_TOTAL))

    def _pick_winners(self, gw: dict[str, Any], *, count: int, exclude: set[int] | None = None, guild: discord.Guild | None = None) -> list[int]:
        entries_map = self._participant_entries_map(gw, guild=guild)
        exclude = exclude or set()
        pool: list[int] = []
        weights: list[int] = []
        for uid, entries in entries_map.items():
            if uid in exclude:
                continue
            if guild is not None:
                member = guild.get_member(uid)
                if member is not None and member.bot:
                    continue
            pool.append(uid)
            weights.append(max(1, int(entries)))
        if not pool or count <= 0:
            return []

        winners: list[int] = []
        # Weighted random without replacement.
        for _ in range(min(count, len(pool))):
            total = sum(weights)
            if total <= 0:
                break
            pick = random.randint(1, total)
            acc = 0
            idx = 0
            for i, w in enumerate(weights):
                acc += w
                if pick <= acc:
                    idx = i
                    break
            winners.append(pool.pop(idx))
            weights.pop(idx)
        return winners

    def _award_coins(self, guild: discord.Guild, gw: dict[str, Any], winners: list[int]) -> tuple[bool, str]:
        if not gw.get("coin_enabled"):
            return False, ""
        amount = int(gw.get("coin_amount", 0))
        if amount <= 0 or not winners:
            return False, "Nenhuma moeda para entregar."
        economy = self.bot.get_cog("EconomyCog")
        if economy is None or not hasattr(economy, "account") or not hasattr(economy, "add_coins"):
            return False, "⚠️ Sistema de economia não está carregado; as moedas não foram entregues automaticamente."
        cfg = economy.config(guild.id) if hasattr(economy, "config") else self._coin_config(guild.id)
        granted_lines: list[str] = []
        for uid in winners:
            account = economy.account(guild.id, uid)
            granted = economy.add_coins(account, amount)
            granted_lines.append(f"<@{uid}>: +{coin_label(cfg, granted)}")
        try:
            economy.save()
        except Exception:
            # add_coins already marks dirty; save loop may persist later
            pass
        return True, "Moedas entregues automaticamente:\n" + "\n".join(granted_lines)

    def _can_manage_giveaway(self, interaction: discord.Interaction, gw: dict[str, Any]) -> bool:
        if is_server_manager(interaction):
            return True
        try:
            return int(gw.get("host_id", 0)) == int(interaction.user.id)
        except Exception:
            return False

    def _delivery_embed(self, gw: dict[str, Any], *, guild: discord.Guild | None) -> discord.Embed:
        prize = str(gw.get("prize") or "Sorteio")
        conf = gw.get("delivery_confirmation") if isinstance(gw.get("delivery_confirmation"), dict) else {}
        confirmed_by = conf.get("confirmed_by")
        confirmed_at = conf.get("confirmed_at")
        note = str(conf.get("note") or "Entrega confirmada.")
        image_url = str(conf.get("image_url") or "").strip()
        embed = discord.Embed(
            title=f"✅ Prêmio entregue: {prize}",
            description=note,
            color=discord.Color.green(),
            timestamp=datetime.fromtimestamp(int(confirmed_at), tz=timezone.utc) if confirmed_at else datetime.now(timezone.utc),
        )
        winners = gw.get("winners") if isinstance(gw.get("winners"), list) else []
        if winners:
            embed.add_field(name="Ganhador(es)", value=_safe_mentions([int(x) for x in winners if str(x).isdigit()]), inline=False)
        embed.add_field(name="Confirmado por", value=f"<@{int(confirmed_by)}>" if confirmed_by else "—", inline=True)
        if image_url:
            embed.set_image(url=image_url)
        if guild and guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.set_footer(text="Comprovação de entrega do sorteio")
        return embed

    async def handle_join(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.message is None:
            await self._safe_interaction_reply(interaction, "❌ Use este botão dentro de um servidor.", ephemeral=True)
            return

        gw = self._get_giveaway(int(interaction.message.id))
        if gw is None:
            await self._safe_interaction_reply(interaction, "❌ Este sorteio não foi encontrado (pode ter sido removido).", ephemeral=True)
            return
        if gw.get("ended"):
            await self._safe_interaction_reply(interaction, "⏹️ Este sorteio já foi encerrado.", ephemeral=True)
            return
        if int(gw.get("ends_at", 0)) <= _now_ts():
            await self._safe_interaction_reply(interaction, "⏳ Este sorteio já terminou. Aguarde a finalização.", ephemeral=True)
            return

        user_id = int(interaction.user.id)
        participants = self._normalize_participants(gw)
        if user_id in set(participants):
            entries_map = self._participant_entries_map(gw)
            my_entries = max(1, int(entries_map.get(user_id, 1) or 1))
            await self._safe_interaction_reply(interaction, f"ℹ️ Você já está participando deste sorteio (**{my_entries}** entrada(s)).", ephemeral=True)
            return

        # compute entries (1 base + max role bonus among configured roles the user has)
        member = interaction.user if isinstance(interaction.user, discord.Member) else interaction.guild.get_member(user_id)
        entries = self._calc_entries_for_member(gw, member) if member is not None else 1

        participants.append(user_id)
        entries_map = self._participant_entries_map(gw)
        entries_map[user_id] = max(1, int(entries))
        gw["participants"] = participants
        gw["participant_entries"] = {str(k): int(v) for k, v in entries_map.items() if int(v) > 0}
        gw["updated_at"] = _now_ts()
        self._set_giveaway(int(interaction.message.id), gw)

        embed = self._build_active_embed(gw, guild=interaction.guild)
        view = GiveawayJoinView(self, count=len(participants))
        try:
            if not interaction.response.is_done():
                await interaction.response.edit_message(embed=embed, view=view)
            else:
                await interaction.message.edit(embed=embed, view=view)
                await interaction.followup.send("✅ Você entrou no sorteio!", ephemeral=True)
        except discord.NotFound:
            await self._safe_interaction_reply(interaction, "❌ Não consegui atualizar a mensagem do sorteio (mensagem não encontrada).", ephemeral=True)
        except Exception:
            await self._safe_interaction_reply(interaction, "✅ Entrada registrada! (não consegui atualizar o contador na mensagem agora)", ephemeral=True)


    async def handle_delivery_button(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.message is None:
            await self._safe_interaction_reply(interaction, "❌ Use este botão dentro de um servidor.", ephemeral=True)
            return
        gw = self._get_giveaway(int(interaction.message.id))
        if gw is None:
            # button may be on the delivery prompt message; resolve by stored delivery_announcement_message_id
            for _mid, item in list(self.state.get("giveaways", {}).items()):
                if not isinstance(item, dict):
                    continue
                if int(item.get("delivery_announcement_message_id", 0) or 0) == int(interaction.message.id):
                    gw = item
                    break
        if gw is None:
            await self._safe_interaction_reply(interaction, "❌ Sorteio não encontrado para esta confirmação.", ephemeral=True)
            return
        if gw.get("coin_enabled"):
            await self._safe_interaction_reply(interaction, "ℹ️ Sorteios de moedas são automáticos e não usam confirmação manual.", ephemeral=True)
            return
        if self._delivery_already_confirmed(gw):
            await self._safe_interaction_reply(interaction, "✅ Este prêmio já foi confirmado como entregue.", ephemeral=True)
            return
        if not self._can_manage_giveaway(interaction, gw):
            await self._safe_interaction_reply(interaction, "❌ Apenas o criador do sorteio ou a staff pode confirmar a entrega.", ephemeral=True)
            return
        gw_message_id = int(gw.get("message_id", 0) or 0)
        if gw_message_id <= 0:
            for k, v in self.state.get("giveaways", {}).items():
                if v is gw:
                    try:
                        gw_message_id = int(k)
                    except Exception:
                        pass
                    break
        await interaction.response.send_modal(GiveawayDeliveryModal(self, giveaway_message_id=gw_message_id))

    async def start_delivery_proof_wait(self, interaction: discord.Interaction, gw_id: int, *, note: str, proof_input: str = "") -> None:
        if interaction.guild is None or interaction.channel is None:
            await self._safe_interaction_reply(interaction, "❌ Use este fluxo dentro de um servidor.", ephemeral=True)
            return
        key = (interaction.guild.id, interaction.channel.id, interaction.user.id)
        self._pending_delivery_proofs[key] = {
            "gw_id": int(gw_id),
            "note": str(note),
            "expires_at": _now_ts() + 180,
            "delivery_message_id": int(interaction.message.id) if interaction.message else 0,
        }
        await self._safe_interaction_reply(
            interaction,
            "📸 Envie a **imagem de comprovação** neste canal em até **3 minutos** (como anexo).\n"
            "Se quiser cancelar, envie `cancelar`.",
            ephemeral=True,
        )

    async def handle_participants(self, interaction: discord.Interaction) -> None:
        # Ack imediato (ephemeral) para evitar timeout da interação (3s),
        # inclusive quando a montagem da lista demorar.
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
        except Exception:
            # Se o defer falhar (ex.: interação já expirada), seguimos e tentamos
            # responder via _safe_interaction_reply (que também lida com fallbacks).
            pass

        try:
            if interaction.message is None or interaction.guild is None:
                await self._safe_interaction_reply(interaction, "❌ Não foi possível identificar este sorteio.", ephemeral=True)
                return
            gw = self._get_giveaway(int(interaction.message.id))
            if gw is None:
                await self._safe_interaction_reply(interaction, "❌ Este sorteio não foi encontrado (pode ter sido removido).", ephemeral=True)
                return
            guild = interaction.guild
            participants = self._normalize_participants(gw)
            if not participants:
                embed = discord.Embed(
                    title="👥 Participantes do sorteio",
                    description="Ainda não há participantes neste sorteio.",
                    color=discord.Color.blurple(),
                )
                prize = str(gw.get("prize") or "Sorteio")
                embed.add_field(name="Prêmio", value=prize[:1024], inline=False)
                await self._safe_interaction_reply(interaction, embed=embed, ephemeral=True)
                return

            entries_map = self._participant_entries_map(gw, guild=guild)
            ranked = sorted(participants, key=lambda uid: (-int(entries_map.get(uid, 1) or 1), uid))
            total_entries = sum(max(1, int(entries_map.get(uid, 1) or 1)) for uid in ranked)

            lines: list[str] = []
            for i, uid in enumerate(ranked, start=1):
                e = max(1, int(entries_map.get(uid, 1) or 1))
                suffix = "entrada" if e == 1 else "entradas"
                lines.append(f"`{i:>2}.` <@{uid}> — **{e}** {suffix}")

            per_page = 20
            pages: list[list[str]] = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[]]
            embeds: list[discord.Embed] = []
            total_pages = len(pages)
            prize = str(gw.get("prize") or "Sorteio")
            role_bonus_txt = format_role_bonus_entries(gw.get("role_bonus_entries") or {}, guild=guild)
            for idx, chunk in enumerate(pages, start=1):
                desc = "\n".join(chunk) if chunk else "Sem participantes."
                embed = discord.Embed(
                    title="👥 Participantes do sorteio",
                    description=desc,
                    color=discord.Color.blurple(),
                    timestamp=datetime.now(timezone.utc),
                )
                embed.add_field(name="Prêmio", value=prize[:1024], inline=False)
                embed.add_field(name="Participantes", value=str(len(ranked)), inline=True)
                embed.add_field(name="Entradas totais", value=str(total_entries), inline=True)
                if role_bonus_txt and role_bonus_txt != "Nenhum":
                    shown = role_bonus_txt if len(role_bonus_txt) <= 1024 else (role_bonus_txt[:1021] + "...")
                    embed.add_field(name="🎭 Bônus por cargo", value=shown, inline=False)
                embed.set_footer(text=f"Sorteio #{int(interaction.message.id)} • Página {idx}/{total_pages}")
                embeds.append(embed)

            view = GiveawayParticipantsView(embeds)
            await self._safe_interaction_reply(interaction, embed=embeds[0], view=view, ephemeral=True)
        except Exception as exc:
            # Nunca deixar a interação sem resposta; usa followup quando já foi deferida.
            try:
                await self._safe_interaction_reply(
                    interaction,
                    f"❌ Não foi possível carregar os participantes agora. Tente novamente. ({type(exc).__name__})",
                    ephemeral=True,
                )
            except Exception:
                pass


    def _is_common_giveaway(self, gw: dict[str, Any]) -> bool:
        return not bool(gw.get("coin_enabled"))

    def _looks_like_image_url(self, url: str) -> bool:
        return _looks_like_image_url(url)

    async def _finalize_delivery_confirmation(
        self,
        guild: discord.Guild,
        channel: discord.abc.Messageable,
        actor: discord.abc.User,
        *,
        gw_id: int,
        note: str,
        image_url: str = "",
        image_filename: str = "comprovante.png",
        image_bytes: bytes | None = None,
        source_message: discord.Message | None = None,
    ) -> tuple[bool, str]:
        gw = self._get_giveaway(gw_id)
        if gw is None:
            return False, "sorteio não encontrado."
        if not self._is_common_giveaway(gw):
            return False, "este fluxo é apenas para sorteios comuns (moedas são automáticas)."
        if self._delivery_already_confirmed(gw):
            return True, "já confirmado."
        if not self._can_manage_giveaway_simple(actor.id, gw, guild):
            # fallback: allow if actor can manage guild or is host
            if not (int(gw.get("host_id", 0) or 0) == int(actor.id)):
                member = guild.get_member(int(actor.id))
                if member is None:
                    try:
                        member = await guild.fetch_member(int(actor.id))
                    except Exception:
                        member = None
                perms = getattr(member, "guild_permissions", None) if member else None
                is_manager = bool(
                    getattr(perms, "administrator", False)
                    or getattr(perms, "manage_guild", False)
                    or getattr(perms, "manage_messages", False)
                )
                if not is_manager:
                    return False, "você não tem permissão para confirmar esta entrega."

        now = _now_ts()
        conf = {
            "confirmed_by": int(actor.id),
            "confirmed_at": now,
            "note": (note or "Entrega confirmada.").strip()[:500],
            "image_url": (image_url or "").strip(),
            "proof_input": (image_url or "").strip(),
        }
        gw["delivery_confirmation"] = conf
        gw["updated_at"] = now
        # keep ended=true; do not touch coin fields
        self._set_giveaway(gw_id, gw)

        embed = self._delivery_embed(gw, guild=guild)
        file = None
        safe_name = (image_filename or "comprovante.png").strip() or "comprovante.png"
        if "." not in safe_name:
            safe_name = safe_name + ".png"
        if image_bytes:
            file = discord.File(fp=io.BytesIO(image_bytes), filename=safe_name)
            # when uploading as attachment, show it in embed
            embed.set_image(url=f"attachment://{safe_name}")

        sent_msg = None
        try:
            if source_message is not None:
                # Reply to the delivery prompt message (or source message) when possible
                if file is not None:
                    sent_msg = await source_message.reply(embed=embed, file=file, mention_author=False)
                else:
                    sent_msg = await source_message.reply(embed=embed, mention_author=False)
            elif isinstance(channel, (discord.TextChannel, discord.Thread)):
                if file is not None:
                    sent_msg = await channel.send(embed=embed, file=file)
                else:
                    sent_msg = await channel.send(embed=embed)
        except Exception as exc:
            # fallback: try channel without file embed image
            try:
                if isinstance(channel, (discord.TextChannel, discord.Thread)):
                    if image_bytes:
                        file2 = discord.File(fp=io.BytesIO(image_bytes), filename=safe_name)
                        sent_msg = await channel.send(embed=embed, file=file2)
                    else:
                        sent_msg = await channel.send(embed=embed)
            except Exception:
                return False, f"falha ao publicar confirmação: {exc}"

        # record jump url / ids
        conf["confirmation_jump_url"] = sent_msg.jump_url if sent_msg else ""
        conf["confirmation_message_id"] = int(sent_msg.id) if sent_msg else 0
        gw["delivery_confirmation"] = conf
        gw["updated_at"] = _now_ts()
        self._set_giveaway(gw_id, gw)

        # Try to disable the button on the original delivery prompt message
        prompt_msg = source_message
        try:
            # if source_message is the proof upload message, we want the prompt message (with button)
            prompt_id = int(gw.get("delivery_announcement_message_id", 0) or 0)
            if prompt_msg is None or (prompt_id and int(getattr(prompt_msg, "id", 0) or 0) != prompt_id):
                if prompt_id and isinstance(channel, (discord.TextChannel, discord.Thread)):
                    try:
                        prompt_msg = await channel.fetch_message(prompt_id)
                    except Exception:
                        prompt_msg = source_message
            if prompt_msg is not None:
                disabled_view = GiveawayDeliveryView(self)
                for child in disabled_view.children:
                    if isinstance(child, discord.ui.Button):
                        child.disabled = True
                        if child.custom_id == "kingxf:giveaway:delivery_confirm":
                            child.label = "Entrega confirmada"
                            child.style = discord.ButtonStyle.secondary
                try:
                    await prompt_msg.edit(view=disabled_view)
                except Exception:
                    pass
        except Exception:
            pass

        return True, ""

    def _can_manage_giveaway_simple(self, user_id: int, gw: dict[str, Any], guild: discord.Guild | None) -> bool:
        try:
            if int(gw.get("host_id", 0) or 0) == int(user_id):
                return True
        except Exception:
            pass
        return False

    async def handle_delivery_modal_submit(
        self,
        interaction: discord.Interaction,
        gw_id: int,
        *,
        note: str,
        proof_input: str = "",
        image_url: str = "",
        image_filename: str = "",
        image_bytes: bytes | None = None,
        source_message: discord.Message | None = None,
    ) -> None:
        if interaction.guild is None:
            await self._safe_interaction_reply(interaction, "Use este fluxo dentro de um servidor.", ephemeral=True)
            return
        gw = self._get_giveaway(gw_id)
        if gw is None:
            await self._safe_interaction_reply(interaction, "Sorteio não encontrado.", ephemeral=True)
            return
        if not self._is_common_giveaway(gw):
            await self._safe_interaction_reply(interaction, "Este fluxo é apenas para sorteios comuns. Sorteios de moedas são automáticos.", ephemeral=True)
            return
        if self._delivery_already_confirmed(gw):
            conf = gw.get("delivery_confirmation") if isinstance(gw.get("delivery_confirmation"), dict) else {}
            jump = conf.get("confirmation_jump_url")
            msg = "Esta entrega já foi confirmada."
            if isinstance(jump, str) and jump:
                msg += f"\nComprovação: {jump}"
            await self._safe_interaction_reply(interaction, msg, ephemeral=True)
            return
        if not self._can_manage_giveaway(interaction, gw):
            await self._safe_interaction_reply(interaction, "Apenas o organizador do sorteio ou um gerente do servidor pode confirmar a entrega.", ephemeral=True)
            return

        note = (note or "").strip()
        proof = (proof_input or image_url or "").strip()
        if not note:
            await self._safe_interaction_reply(interaction, "Informe a mensagem de confirmação da entrega.", ephemeral=True)
            return

        # URL path: confirm immediately.
        if proof and proof.lower() not in {"anexar", "anexo", "attachment", "imagem", "foto"}:
            if not self._looks_like_image_url(proof):
                await self._safe_interaction_reply(
                    interaction,
                    "Forneça uma URL válida de imagem (http/https) ou digite `ANEXAR` para enviar a imagem como anexo no canal.",
                    ephemeral=True,
                )
                return
            # Ack within Discord's 3s window before network I/O (send/edit/fetch).
            if not interaction.response.is_done():
                try:
                    await interaction.response.defer(ephemeral=True, thinking=True)
                except Exception:
                    # If already acknowledged/expired, continue and let safe reply handle it.
                    pass
            try:
                ok, err = await self._finalize_delivery_confirmation(
                    interaction.guild,
                    interaction.channel,
                    interaction.user,
                    gw_id=gw_id,
                    note=note,
                    image_url=proof,
                    image_filename=image_filename or "comprovante.png",
                    image_bytes=image_bytes,
                    source_message=source_message or interaction.message,
                )
            except Exception as exc:
                ok, err = False, f"erro interno: {exc}"
            if ok:
                await self._safe_interaction_reply(interaction, "✅ Entrega confirmada e registrada com sucesso.", ephemeral=True)
            else:
                await self._safe_interaction_reply(interaction, f"❌ Não foi possível confirmar a entrega: {err}", ephemeral=True)
            return

        # Attachment path (modal cannot receive files): ask user to upload next image in channel.
        if interaction.channel is None or interaction.message is None or interaction.guild is None:
            await self._safe_interaction_reply(interaction, "Não consegui iniciar a coleta da imagem neste canal.", ephemeral=True)
            return
        key = (interaction.guild.id, interaction.channel.id, interaction.user.id)
        self._pending_delivery_proofs[key] = {
            "gw_id": gw_id,
            "note": note,
            "expires_at": _now_ts() + 180,
            "delivery_message_id": int(interaction.message.id),
        }
        await self._safe_interaction_reply(
            interaction,
            "Mensagem recebida. Agora envie a **imagem de comprovação** neste canal em até **3 minutos** (como anexo). "
            "Eu vou registrar a confirmação automaticamente neste sorteio. Para cancelar, envie `cancelar`.",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not isinstance(message.channel, (discord.TextChannel, discord.Thread)):
            return
        key = (message.guild.id, message.channel.id, message.author.id)
        pending = self._pending_delivery_proofs.get(key)
        if not pending:
            return
        if int(pending.get("expires_at", 0)) < _now_ts():
            self._pending_delivery_proofs.pop(key, None)
            return

        content = (message.content or "").strip().lower()
        if content in {"cancelar", "cancel"}:
            self._pending_delivery_proofs.pop(key, None)
            try:
                await message.reply("Confirmação de entrega cancelada.", mention_author=False)
            except Exception:
                pass
            return

        attachment = None
        for att in message.attachments:
            ctype = (att.content_type or "").lower()
            if ctype.startswith("image/") or any((att.filename or "").lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp")):
                attachment = att
                break
        if attachment is None:
            if message.attachments:
                try:
                    await message.reply("Envie uma imagem válida (png/jpg/webp/gif) como comprovante, ou digite `cancelar`.", mention_author=False)
                except Exception:
                    pass
            return

        gw_id = int(pending.get("gw_id", 0))
        note = str(pending.get("note") or "Entrega confirmada.")
        source_message = None
        delivery_message_id = pending.get("delivery_message_id")
        if delivery_message_id:
            try:
                source_message = await message.channel.fetch_message(int(delivery_message_id))
            except Exception:
                source_message = None

        try:
            image_bytes = await attachment.read()
        except Exception:
            try:
                await message.reply("Não consegui ler a imagem anexada. Tente novamente.", mention_author=False)
            except Exception:
                pass
            return

        ok, err = await self._finalize_delivery_confirmation(
            message.guild,
            message.channel,
            message.author,
            gw_id=gw_id,
            note=note,
            image_url="",
            image_filename=attachment.filename or "comprovante.png",
            image_bytes=image_bytes,
            source_message=source_message,
        )
        self._pending_delivery_proofs.pop(key, None)
        if ok:
            try:
                await message.reply("Entrega confirmada e registrada com a imagem anexada.", mention_author=False)
            except Exception:
                pass
        else:
            try:
                await message.reply(f"Não foi possível confirmar a entrega: {err}", mention_author=False)
            except Exception:
                pass

    async def publish_giveaway(self, interaction: discord.Interaction, draft: GiveawayDraft, *, parent_view: "GiveawayDraftView | None" = None) -> None:
        if interaction.guild is None or interaction.channel is None:
            await self._safe_interaction_reply(interaction, "❌ Use este comando dentro de um servidor.", ephemeral=True)
            return

        # Acknowledge within Discord's 3s window before network I/O (fetch/send/edit).
        if not interaction.response.is_done():
            try:
                await interaction.response.defer(ephemeral=True, thinking=True)
            except Exception:
                pass

        channel = interaction.guild.get_channel(int(draft.channel_id)) or interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            try:
                fetched = await interaction.guild.fetch_channel(int(draft.channel_id))
            except Exception:
                fetched = None
            if isinstance(fetched, (discord.TextChannel, discord.Thread)):
                channel = fetched
            else:
                await self._safe_interaction_reply(interaction, "❌ Canal inválido para publicar o sorteio.", ephemeral=True)
                return

        now = _now_ts()
        ends_at = now + max(60, int(draft.duration_seconds or 3600))
        payload: dict[str, Any] = {
            "guild_id": int(interaction.guild.id),
            "channel_id": int(channel.id),
            "host_id": int(interaction.user.id),
            "prize": str(draft.prize or "Sorteio").strip() or "Sorteio",
            "description": str(draft.description or "Sem descrição.").strip() or "Sem descrição.",
            "winners_count": max(1, int(draft.winners_count or 1)),
            "duration_seconds": int(draft.duration_seconds or 3600),
            "ends_at": ends_at,
            "created_at": now,
            "updated_at": now,
            "ended": False,
            "participants": [],
            "participant_entries": {},
            "role_bonus_entries": {str(k): int(v) for k, v in normalize_role_bonus_entries(draft.role_bonus_entries or {}).items()},
            "winners": [],
            "coin_enabled": bool(draft.coin_enabled),
            "coin_amount": int(draft.coin_amount or 0),
            "coin_winners": int(draft.coin_winners or 0),
            "coin_awarded": False,
            "coin_winner_ids": [],
            "delivery_confirmed": False,
        }

        embed = self._build_active_embed(payload, guild=interaction.guild)
        view = GiveawayJoinView(self, count=0)
        try:
            msg = await channel.send(embed=embed, view=view)
        except Exception as exc:
            await self._safe_interaction_reply(interaction, f"❌ Falha ao publicar o sorteio no canal: {exc}", ephemeral=True)
            return

        payload["message_id"] = int(msg.id)
        self._set_giveaway(msg.id, payload)

        # Disable the draft view to prevent duplicate publishes
        if parent_view is not None:
            for child in parent_view.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
            try:
                if interaction.message:
                    await interaction.message.edit(view=parent_view)
            except Exception:
                pass

        await self._safe_interaction_reply(
            interaction,
            f"✅ Sorteio publicado em {channel.mention}! [Ir para a mensagem]({msg.jump_url})",
            ephemeral=True,
        )

    async def _post_delivery_confirmation_prompt(self, *, gw: dict[str, Any], message_id: int, channel: discord.abc.Messageable | None, reference_msg: discord.Message | None, winners: list[int]) -> bool:
        # Post the 'Ja entregue' button for common giveaways. Returns True if posted/present.
        if gw.get("coin_enabled") or not winners:
            return False
        if self._delivery_already_confirmed(gw):
            return True

        existing_id = int(gw.get("delivery_announcement_message_id", 0) or 0)
        if existing_id and isinstance(channel, (discord.TextChannel, discord.Thread)):
            try:
                existing_msg = await channel.fetch_message(existing_id)
                if existing_msg is not None:
                    return True
            except Exception:
                # message may have been deleted; allow repost
                pass

        text = f"🎉 Sorteio encerrado! Parabéns {_safe_mentions(winners, limit=20)}! Você ganhou **{gw.get('prize', 'o sorteio')}**!"
        text += "\n\n📦 Quando o prêmio for entregue, o responsável pode confirmar clicando no botão abaixo."
        view = GiveawayDeliveryView(self)
        ann = None

        if reference_msg is not None:
            try:
                ann = await reference_msg.reply(text, mention_author=False, view=view, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
            except Exception as exc:
                print(f"[giveaway] reply delivery prompt failed for {message_id}: {type(exc).__name__}: {exc}")
                ann = None

        if ann is None and isinstance(channel, (discord.TextChannel, discord.Thread)):
            try:
                ann = await channel.send(text, view=view, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
            except Exception as exc:
                print(f"[giveaway] send delivery prompt failed for {message_id}: {type(exc).__name__}: {exc}")
                ann = None

        if ann is not None:
            gw["delivery_announcement_message_id"] = int(ann.id)
            gw["delivery_prompt_posted_at"] = _now_ts()
            gw["updated_at"] = _now_ts()
            self._set_giveaway(message_id, gw)
            return True
        return False

    async def _finalize_giveaway(self, message_id: int, *, reason: str = "Tempo encerrado") -> None:
        gw = self._get_giveaway(message_id)
        if gw is None:
            return

        # Self-heal: ended common giveaway missing the delivery confirmation button.
        if gw.get("ended"):
            winners_existing = [int(x) for x in (gw.get("winners") or []) if str(x).isdigit()]
            if (not gw.get("coin_enabled")) and winners_existing and not self._delivery_already_confirmed(gw):
                channel = self.bot.get_channel(int(gw.get("channel_id", 0) or 0))
                guild = self.bot.get_guild(int(gw.get("guild_id", 0) or 0))
                if channel is None and guild is not None:
                    try:
                        channel = await guild.fetch_channel(int(gw.get("channel_id", 0) or 0))
                    except Exception:
                        channel = None
                if channel is None:
                    try:
                        channel = await self.bot.fetch_channel(int(gw.get("channel_id", 0) or 0))
                    except Exception:
                        channel = None
                msg = None
                if isinstance(channel, (discord.TextChannel, discord.Thread)):
                    try:
                        msg = await channel.fetch_message(message_id)
                    except Exception:
                        msg = None
                await self._post_delivery_confirmation_prompt(
                    gw=gw,
                    message_id=message_id,
                    channel=channel if isinstance(channel, (discord.TextChannel, discord.Thread)) else None,
                    reference_msg=msg,
                    winners=winners_existing,
                )
            return

        guild_id = int(gw.get("guild_id", 0) or 0)
        channel_id = int(gw.get("channel_id", 0) or 0)
        guild = self.bot.get_guild(guild_id)
        if guild is None and guild_id:
            try:
                guild = await self.bot.fetch_guild(guild_id)
            except Exception:
                guild = None

        winners_count = max(1, int(gw.get("winners_count", 1) or 1))
        winners: list[int] = []
        if guild is not None:
            winners = self._pick_winners(gw, count=winners_count, exclude=set(), guild=guild)
        else:
            raw = [int(x) for x in (gw.get("participants") or []) if str(x).isdigit()]
            raw = list(dict.fromkeys(raw))
            winners = random.sample(raw, min(winners_count, len(raw))) if raw else []

        coin_note = ""
        coin_delivered = False
        if guild is not None and gw.get("coin_enabled") and winners:
            coin_delivered, coin_note = self._award_coins(guild, gw, winners)

        now = _now_ts()
        gw["ended"] = True
        gw["ends_at"] = min(int(gw.get("ends_at", now) or now), now)
        gw["ended_at"] = now
        gw["updated_at"] = now
        gw["winners"] = winners
        gw["finalize_reason"] = reason
        if coin_delivered:
            gw["coin_awarded"] = True
            existing = [int(x) for x in (gw.get("coin_winner_ids") or []) if str(x).isdigit()]
            gw["coin_winner_ids"] = list(dict.fromkeys(existing + winners))
        self._set_giveaway(message_id, gw)

        # Resolve channel/message (best effort)
        channel = self.bot.get_channel(channel_id) if channel_id else None
        if channel is None and guild is not None and channel_id:
            try:
                channel = await guild.fetch_channel(channel_id)
            except Exception:
                channel = None
        if channel is None and channel_id:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception:
                channel = None

        msg = None
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            try:
                msg = await channel.fetch_message(message_id)
            except Exception as exc:
                print(f"[giveaway] fetch giveaway message failed for {message_id}: {type(exc).__name__}: {exc}")
                msg = None

        ended_embed = self._build_ended_embed(gw, winners, guild=guild, note=reason)
        ended_view = GiveawayJoinView(self, count=len(gw.get("participants") or []))
        for child in ended_view.children:
            if isinstance(child, discord.ui.Button) and getattr(child, "custom_id", "") == "kingxf:giveaway:join":
                child.disabled = True
                child.label = f"Participar ({len(gw.get('participants') or [])})"

        if msg is not None:
            try:
                await msg.edit(embed=ended_embed, view=ended_view)
            except Exception as exc:
                print(f"[giveaway] failed to edit ended giveaway message {message_id}: {type(exc).__name__}: {exc}")

        # Announce / post delivery prompt
        try:
            if winners:
                if gw.get("coin_enabled"):
                    text = f"🎉 Sorteio encerrado! Parabéns {_safe_mentions(winners, limit=20)}! Você ganhou **{gw.get('prize', 'o sorteio')}**!"
                    if coin_delivered:
                        cfg = self._coin_config(guild.id) if guild else {}
                        text += f"\n💰 Moedas depositadas automaticamente ({coin_label(cfg, int(gw.get('coin_amount', 0)))} por ganhador)."
                    elif coin_note:
                        text += f"\n{coin_note}"
                    if msg is not None:
                        await msg.reply(text, mention_author=False, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
                    elif isinstance(channel, (discord.TextChannel, discord.Thread)):
                        await channel.send(text, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
                else:
                    posted = await self._post_delivery_confirmation_prompt(
                        gw=gw,
                        message_id=message_id,
                        channel=channel if isinstance(channel, (discord.TextChannel, discord.Thread)) else None,
                        reference_msg=msg,
                        winners=winners,
                    )
                    if not posted:
                        # Last resort: plain message with view so it's visible
                        fallback = f"🎉 Sorteio encerrado! Parabéns {_safe_mentions(winners, limit=20)}! Você ganhou **{gw.get('prize', 'o sorteio')}**!\n\n⚠️ Não consegui postar o botão de confirmação automaticamente. Use o botão abaixo."
                        try:
                            target = msg.channel if msg is not None else (channel if isinstance(channel, (discord.TextChannel, discord.Thread)) else None)
                            if target is not None:
                                ann = await target.send(fallback, view=GiveawayDeliveryView(self), allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
                                gw["delivery_announcement_message_id"] = int(ann.id)
                                gw["delivery_prompt_posted_at"] = _now_ts()
                                gw["updated_at"] = _now_ts()
                                self._set_giveaway(message_id, gw)
                        except Exception as exc:
                            print(f"[giveaway] failed to post delivery prompt fallback {message_id}: {type(exc).__name__}: {exc}")
            else:
                text = "⏰ Sorteio encerrado, mas não houve participantes válidos."
                if msg is not None:
                    await msg.reply(text, mention_author=False)
                elif isinstance(channel, (discord.TextChannel, discord.Thread)):
                    await channel.send(text)
        except Exception as exc:
            print(f"[giveaway] finalize announce/prompt failed for {message_id}: {type(exc).__name__}: {exc}")

    async def cog_load(self) -> None:
        # Re-register persistent views so buttons keep working after bot restart.
        try:
            self.bot.add_view(GiveawayJoinView(self))
            self.bot.add_view(GiveawayDeliveryView(self))
        except Exception:
            pass

    @tasks.loop(seconds=CHECK_INTERVAL_SECONDS)
    async def giveaway_watchdog(self) -> None:
        now = _now_ts()
        giveaways = list((self.data.get("giveaways") or {}).items())
        for key, gw in giveaways:
            if not isinstance(gw, dict):
                continue
            message_id = int(gw.get("message_id", 0) or 0) or (int(key) if str(key).isdigit() else 0)
            if not message_id:
                continue

            if gw.get("ended"):
                # Self-heal: common giveaways that ended but never got the "Já entregue" button/menu
                # (or the announcement message was deleted). _finalize_giveaway() no-ops safely for ended giveaways.
                try:
                    winners_existing = [int(x) for x in (gw.get("winners") or []) if str(x).isdigit()]
                    needs_prompt = (
                        (not gw.get("coin_enabled"))
                        and bool(winners_existing)
                        and (not self._delivery_already_confirmed(gw))
                    )
                    if needs_prompt:
                        await self._finalize_giveaway(message_id, reason=str(gw.get("finalize_reason") or "Tempo encerrado"))
                except Exception as exc:
                    print(f"[giveaway_watchdog] failed to self-heal delivery prompt {message_id}: {type(exc).__name__}: {exc}")
                continue

            ends_at = int(gw.get("ends_at", 0) or 0)
            if ends_at <= now:
                try:
                    await self._finalize_giveaway(message_id, reason="Tempo encerrado")
                except Exception as exc:
                    print(f"[giveaway_watchdog] failed to finalize {message_id}: {type(exc).__name__}: {exc}")

    @giveaway_watchdog.before_loop
    async def before_giveaway_watchdog(self) -> None:
        await self.bot.wait_until_ready()

    # ---------------- Commands ----------------

    @giveaway.command(name="create", description="Cria um sorteio interativo com dashboard.")
    @app_commands.guild_only()
    async def giveaway_create(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("❌ Você precisa de permissão de Gerenciar Servidor para criar sorteios.", ephemeral=True)
            return
        if interaction.channel is None or interaction.guild is None:
            await interaction.response.send_message("❌ Não foi possível identificar o canal/servidor atual.", ephemeral=True)
            return
        # Abre o dashboard (modal) inicial de configuração do sorteio
        await interaction.response.send_modal(GiveawayStep1Modal(self, channel_id=interaction.channel.id))

    @giveaway.command(name="end", description="Encerra um sorteio antes do tempo.")
    @app_commands.guild_only()
    @app_commands.describe(message_id="ID da mensagem do sorteio")
    async def giveaway_end(self, interaction: discord.Interaction, message_id: str) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("❌ Você precisa de permissão de Gerenciar Servidor.", ephemeral=True)
            return
        if not message_id.isdigit():
            await interaction.response.send_message("❌ O ID da mensagem deve conter apenas números.", ephemeral=True)
            return
        gw = self._get_giveaway(int(message_id))
        if gw is None:
            await interaction.response.send_message("❌ Sorteio não encontrado.", ephemeral=True)
            return
        if gw.get("ended"):
            await interaction.response.send_message("ℹ️ Esse sorteio já está encerrado.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._finalize_giveaway(int(message_id), reason="Encerrado manualmente")
        await interaction.followup.send("✅ Sorteio encerrado.", ephemeral=True)

    @giveaway.command(name="reroll", description="Sorteia novamente ganhadores de um sorteio encerrado.")
    @app_commands.guild_only()
    @app_commands.describe(message_id="ID da mensagem do sorteio", quantidade="Quantos novos ganhadores sortear (opcional)")
    async def giveaway_reroll(self, interaction: discord.Interaction, message_id: str, quantidade: app_commands.Range[int, 1, 25] = 1) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("❌ Você precisa de permissão de Gerenciar Servidor.", ephemeral=True)
            return
        if not message_id.isdigit():
            await interaction.response.send_message("❌ O ID da mensagem deve conter apenas números.", ephemeral=True)
            return
        gw = self._get_giveaway(int(message_id))
        if gw is None:
            await interaction.response.send_message("❌ Sorteio não encontrado.", ephemeral=True)
            return
        if not gw.get("ended"):
            await interaction.response.send_message("❌ O sorteio ainda não terminou. Use `/giveaway end` primeiro.", ephemeral=True)
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("❌ Use este comando dentro de um servidor.", ephemeral=True)
            return

        previous = set(int(x) for x in (gw.get("winners") or []) if str(x).isdigit())
        new_winners = self._pick_winners(gw, count=int(quantidade), exclude=previous, guild=guild)
        if not new_winners:
            # if no one left, allow reroll from full pool
            new_winners = self._pick_winners(gw, count=int(quantidade), exclude=set(), guild=guild)
        if not new_winners:
            await interaction.response.send_message("❌ Não há participantes válidos para sortear.", ephemeral=True)
            return

        # Persist reroll winners. For common giveaways, reset delivery confirmation
        # because the confirmed delivery belonged to the previous winner(s).
        gw["winners"] = [int(x) for x in new_winners]
        gw["rerolled_at"] = _now_ts()
        gw["updated_at"] = _now_ts()
        if not gw.get("coin_enabled"):
            gw["delivery_confirmed"] = False
            gw.pop("delivery_confirmation", None)
            gw.pop("delivery_announcement_message_id", None)
            gw.pop("delivery_prompt_posted_at", None)
        self._set_giveaway(int(message_id), gw)

        # Award coins for reroll winners too if coin giveaway is enabled

        # Announce reroll
        channel = guild.get_channel(int(gw.get("channel_id", 0)))
        jump = None
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            try:
                msg = await channel.fetch_message(int(message_id))
                jump = msg.jump_url
                text = f"🔁 Novo sorteio! Parabéns { _safe_mentions(new_winners, limit=20) }! Você ganhou **{gw.get('prize', 'o sorteio')}**!"
                if coin_note:
                    cfg = self._coin_config(guild.id)
                    text += f"\n💰 Moedas depositadas automaticamente ({coin_label(cfg, int(gw.get('coin_amount', 0)))} por ganhador)."
                    await msg.reply(text, mention_author=False)
                elif gw.get("coin_enabled"):
                    await msg.reply(text, mention_author=False)
                else:
                    if self._delivery_already_confirmed(gw):
                        conf = gw.get("delivery_confirmation") or {}
                        text += "\n\n✅ Entrega já confirmada."
                        if conf.get("confirmation_jump_url"):
                            text += f" Comprovante: {conf.get('confirmation_jump_url')}"
                        await msg.reply(text, mention_author=False)
                    else:
                        text += "\n\n✅ Quando o prêmio for entregue, o responsável pode confirmar clicando no botão abaixo."
                        ann = await msg.reply(text, mention_author=False, view=GiveawayDeliveryView(self))
                        gw["delivery_announcement_message_id"] = int(ann.id)
                        self._set_giveaway(int(message_id), gw)
            except Exception:
                pass

        await interaction.response.send_message(
            f"✅ Reroll realizado. Novo(s) ganhador(es): {_safe_mentions(new_winners)}" + (f"\n{jump}" if jump else ""),
            ephemeral=True,
        )

    @giveaway_create.error
    async def giveaway_create_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.CheckFailure):
            msg = "❌ Você não tem permissão para usar este comando."
        else:
            msg = f"❌ Erro ao executar comando: {error}"
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GiveawayCog(bot))
