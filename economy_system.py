"""Economia do King XF: moedas, trabalho, mineração, pesca, daily e loja."""

import asyncio
import json
import random
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button, is_server_manager


DATA_FILE = Path(__file__).resolve().parent / "economy_data.json"
SAVE_INTERVAL = 30
MAX_BALANCE = 1_000_000_000

ORE_NAMES = ("carvao", "ferro", "bronze", "prata", "ouro", "diamante")
FISH_NAMES = ("tuvira", "carpa", "salmao", "atum", "tubarao", "peixe_lua")

ORE_LABELS = {
    "carvao": "Carvão",
    "ferro": "Ferro",
    "bronze": "Bronze",
    "prata": "Prata",
    "ouro": "Ouro",
    "diamante": "Diamante",
}
FISH_LABELS = {
    "tuvira": "Tuvira",
    "carpa": "Carpa",
    "salmao": "Salmão",
    "atum": "Atum",
    "tubarao": "Tubarão",
    "peixe_lua": "Peixe-lua",
}
ORE_MULTIPLIERS = {"carvao": 1, "ferro": 2, "bronze": 3, "prata": 5, "ouro": 8, "diamante": 15}
FISH_MULTIPLIERS = {"tuvira": 1, "carpa": 2, "salmao": 3, "atum": 5, "tubarao": 8, "peixe_lua": 15}

DEFAULT_CONFIG: dict[str, Any] = {
    "coin_name": "moedas",
    "coin_emoji": "🪙",
    "casino_min_bet": 10,
    "casino_max_bet": 1000,
    "casino_cooldown": 5,
    "coinflip_payout": 2,
    "dice_payout": 6,
    "slots_triple_payout": 25,
    "slots_pair_payout": 3,
    "work_min": 25,
    "work_max": 80,
    "mine_min": 20,
    "mine_max": 60,
    "fish_min": 20,
    "fish_max": 60,
    "daily_min": 100,
    "daily_streak_bonus": 25,
    "daily_streak_cap": 10,
    "work_cooldown": 30,
    "mine_cooldown": 20,
    "fish_cooldown": 20,
    "loan_max": 50000,
    "loan_cooldown": 0,
    "debt_cap": 50000,
    "ore_rates": {"carvao": 45, "ferro": 25, "bronze": 15, "prata": 9, "ouro": 5, "diamante": 1},
    "fish_rates": {"tuvira": 40, "carpa": 25, "salmao": 15, "atum": 10, "tubarao": 7, "peixe_lua": 3},
    "shop": [],
}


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
        "coins": 0,
        "debt": 0,
        "lifetime_coins": 0,
        "daily_date": "",
        "streak": 0,
        "work_at": 0,
        "mine_at": 0,
        "fish_at": 0,
        "loan_at": 0,
        "casino_at": 0,
        "casino_bets": 0,
        "casino_wins": 0,
        "casino_losses": 0,
        "casino_profit": 0,
        "ores": {name: 0 for name in ORE_NAMES},
        "fish": {name: 0 for name in FISH_NAMES},
        "inventory": {},
    }


def utc_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utc_ordinal(value: str) -> int:
    try:
        return datetime.strptime(value, "%Y-%m-%d").toordinal()
    except ValueError:
        return 0


def parse_rate_map(value: str, names: tuple[str, ...]) -> dict[str, int]:
    rates: dict[str, int] = {}
    for chunk in value.replace(";", ",").split(","):
        chunk = chunk.strip().lower()
        if not chunk:
            continue
        if ":" not in chunk:
            raise ValueError
        name, raw = (part.strip() for part in chunk.split(":", 1))
        if name not in names or not raw.isdigit():
            raise ValueError
        rates[name] = int(raw)
    if set(rates) != set(names):
        raise ValueError
    if any(rate < 1 or rate > 99 for rate in rates.values()):
        raise ValueError
    if sum(rates.values()) != 100:
        raise ValueError
    return rates


def format_rate_map(rates: dict[str, int], labels: dict[str, str]) -> str:
    return ", ".join(f"{labels[name]} {int(rates.get(name, 0))}%" for name in labels)


def coin_label(config: dict[str, Any], amount: int, *, short: bool = False) -> str:
    name = str(config.get("coin_name") or "moedas")
    emoji = str(config.get("coin_emoji") or "🪙")
    value = f"{int(amount):,}"
    return f"{emoji} {value}" if short else f"{emoji} {value} {name}"


SLOT_SYMBOLS = ("🍒", "🍋", "🔔", "💎", "7️⃣")
SLOT_WEIGHTS = (35, 27, 20, 12, 6)


def weighted_pick(rates: dict[str, int]) -> str:
    roll = random.randint(1, 100)
    total = 0
    for name, rate in rates.items():
        total += int(rate)
        if roll <= total:
            return name
    return next(reversed(rates))


class CoreModal(discord.ui.Modal, title="Valores mínimos e máximos"):
    work_min = discord.ui.TextInput(label="Mínimo /work", max_length=7)
    work_max = discord.ui.TextInput(label="Máximo /work", max_length=7)
    mine_min = discord.ui.TextInput(label="Mínimo /mine", max_length=7)
    mine_max = discord.ui.TextInput(label="Máximo /mine", max_length=7)
    fish_min = discord.ui.TextInput(label="Mínimo /fish", max_length=7)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.work_min.default = str(config["work_min"])
        self.work_max.default = str(config["work_max"])
        self.mine_min.default = str(config["mine_min"])
        self.mine_max.default = str(config["mine_max"])
        self.fish_min.default = str(config["fish_min"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "work_min": int(self.work_min.value),
                "work_max": int(self.work_max.value),
                "mine_min": int(self.mine_min.value),
                "mine_max": int(self.mine_max.value),
                "fish_min": int(self.fish_min.value),
            }
            if any(value < 1 or value > MAX_BALANCE for value in values.values()):
                raise ValueError
            if values["work_min"] > values["work_max"] or values["mine_min"] > values["mine_max"]:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Use inteiros de 1 a 1.000.000.000. Mínimo não pode passar do máximo.",
                ephemeral=True,
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Valores de trabalho, mineração e pesca salvos.", ephemeral=True)


class RewardsModal(discord.ui.Modal, title="Faixas e diária"):
    fish_max = discord.ui.TextInput(label="Máximo /fish", max_length=7)
    daily_min = discord.ui.TextInput(label="Moedas base do /daily", max_length=7)
    daily_streak_bonus = discord.ui.TextInput(label="Bônus por sequência", max_length=7)
    daily_streak_cap = discord.ui.TextInput(label="Limite do bônus", max_length=4)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.fish_max.default = str(config["fish_max"])
        self.daily_min.default = str(config["daily_min"])
        self.daily_streak_bonus.default = str(config["daily_streak_bonus"])
        self.daily_streak_cap.default = str(config["daily_streak_cap"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "fish_max": int(self.fish_max.value),
                "daily_min": int(self.daily_min.value),
                "daily_streak_bonus": int(self.daily_streak_bonus.value),
                "daily_streak_cap": int(self.daily_streak_cap.value),
            }
            config = self.cog.config(self.guild_id)
            if any(value < 0 or value > MAX_BALANCE for value in values.values()):
                raise ValueError
            if values["fish_max"] < int(config["fish_min"]) or values["daily_min"] < 1:
                raise ValueError
            if values["daily_streak_cap"] > 365:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Valores inválidos. Máximo da pesca precisa ser maior que o mínimo.",
                ephemeral=True,
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Faixas e diária salvas.", ephemeral=True)


class CooldownModal(discord.ui.Modal, title="Cooldowns"):
    work_cooldown = discord.ui.TextInput(label="/work em segundos", max_length=5)
    mine_cooldown = discord.ui.TextInput(label="/mine em segundos", max_length=5)
    fish_cooldown = discord.ui.TextInput(label="/fish em segundos", max_length=5)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.work_cooldown.default = str(config["work_cooldown"])
        self.mine_cooldown.default = str(config["mine_cooldown"])
        self.fish_cooldown.default = str(config["fish_cooldown"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "work_cooldown": int(self.work_cooldown.value),
                "mine_cooldown": int(self.mine_cooldown.value),
                "fish_cooldown": int(self.fish_cooldown.value),
            }
            if any(value < 0 or value > 86400 for value in values.values()):
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Use de 0 a 86400 segundos.", ephemeral=True)
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Cooldowns salvos.", ephemeral=True)


class OreRatesModal(discord.ui.Modal, title="Chances dos minérios"):
    rates = discord.ui.TextInput(
        label="mineral:porcentagem",
        placeholder="carvao:45, ferro:25, bronze:15, prata:9, ouro:5, diamante:1",
        style=discord.TextStyle.paragraph,
        max_length=300,
    )

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        rates = cog.config(guild_id)["ore_rates"]
        self.rates.default = ", ".join(f"{name}:{int(rates[name])}" for name in ORE_NAMES)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed = parse_rate_map(self.rates.value, ORE_NAMES)
        except ValueError:
            await interaction.response.send_message(
                "Use os seis minérios com nomes em minúsculas e total 100%.", ephemeral=True
            )
            return
        self.cog.config(self.guild_id)["ore_rates"] = parsed
        self.cog.save()
        await interaction.response.send_message("Chances dos minérios salvas.", ephemeral=True)


class FishRatesModal(discord.ui.Modal, title="Chances dos peixes"):
    rates = discord.ui.TextInput(
        label="peixe:porcentagem",
        placeholder="tuvira:40, carpa:25, salmao:15, atum:10, tubarao:7, peixe_lua:3",
        style=discord.TextStyle.paragraph,
        max_length=300,
    )

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        rates = cog.config(guild_id)["fish_rates"]
        self.rates.default = ", ".join(f"{name}:{int(rates[name])}" for name in FISH_NAMES)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed = parse_rate_map(self.rates.value, FISH_NAMES)
        except ValueError:
            await interaction.response.send_message(
                "Use os seis peixes com nomes em minúsculas e total 100%.", ephemeral=True
            )
            return
        self.cog.config(self.guild_id)["fish_rates"] = parsed
        self.cog.save()
        await interaction.response.send_message("Chances dos peixes salvas.", ephemeral=True)


class ProductModal(discord.ui.Modal, title="Adicionar produto"):
    name = discord.ui.TextInput(label="Nome do produto", max_length=60)
    price = discord.ui.TextInput(label="Preço em moedas", max_length=9)
    kind = discord.ui.TextInput(label="Tipo (cargo ou item)", max_length=10)
    role_id = discord.ui.TextInput(label="ID do cargo", required=False, max_length=20)
    description = discord.ui.TextInput(label="Descrição", required=False, max_length=100)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        self.kind.default = "cargo"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            price = int(self.price.value)
            if not 1 <= price <= MAX_BALANCE:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Preço inválido.", ephemeral=True)
            return
        kind = self.kind.value.strip().lower()
        if kind not in ("cargo", "item"):
            await interaction.response.send_message("Tipo inválido. Use `cargo` ou `item`.", ephemeral=True)
            return
        role_id = 0
        if kind == "cargo":
            raw = self.role_id.value.strip()
            if not raw.isdigit():
                await interaction.response.send_message("Informe o ID do cargo.", ephemeral=True)
                return
            role_id = int(raw)
            if interaction.guild is None or interaction.guild.get_role(role_id) is None:
                await interaction.response.send_message("Cargo não encontrado neste servidor.", ephemeral=True)
                return
        products = self.cog.config(self.guild_id)["shop"]
        if len(products) >= 12:
            await interaction.response.send_message("Limite de 12 produtos atingido.", ephemeral=True)
            return
        products.append(
            {
                "id": self.cog.next_product_id(products),
                "name": self.name.value.strip()[:60],
                "price": price,
                "kind": kind,
                "role_id": role_id,
                "description": self.description.value.strip()[:100],
            }
        )
        self.cog.save()
        await interaction.response.send_message("Produto adicionado à loja.", ephemeral=True)


class RemoveProductModal(discord.ui.Modal, title="Remover produto"):
    product_id = discord.ui.TextInput(label="ID do produto", max_length=4)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not self.product_id.value.strip().isdigit():
            await interaction.response.send_message("ID inválido.", ephemeral=True)
            return
        wanted = int(self.product_id.value.strip())
        products = self.cog.config(self.guild_id)["shop"]
        before = len(products)
        products[:] = [product for product in products if int(product["id"]) != wanted]
        if len(products) == before:
            await interaction.response.send_message("Produto não encontrado.", ephemeral=True)
            return
        self.cog.save()
        await interaction.response.send_message("Produto removido.", ephemeral=True)


class CoinModal(discord.ui.Modal, title="Personalizar moeda"):
    coin_name = discord.ui.TextInput(label="Nome da moeda", max_length=24)
    coin_emoji = discord.ui.TextInput(label="Emoji da moeda", max_length=32)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.coin_name.default = str(config["coin_name"])
        self.coin_emoji.default = str(config["coin_emoji"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name = self.coin_name.value.strip()
        emoji = self.coin_emoji.value.strip()
        if not (2 <= len(name) <= 24) or not (1 <= len(emoji) <= 32):
            await interaction.response.send_message("Nome inválido.", ephemeral=True)
            return
        config = self.cog.config(self.guild_id)
        config["coin_name"] = name
        config["coin_emoji"] = emoji
        self.cog.save()
        await interaction.response.send_message(
            f"Moeda definida como {coin_label(config, 1)}.", ephemeral=True
        )


class CasinoModal(discord.ui.Modal, title="Configurar cassino"):
    casino_min_bet = discord.ui.TextInput(label="Aposta mínima", max_length=9)
    casino_max_bet = discord.ui.TextInput(label="Aposta máxima", max_length=9)
    casino_cooldown = discord.ui.TextInput(label="Cooldown em segundos", max_length=5)
    coinflip_payout = discord.ui.TextInput(label="Pagamento /coinflip", max_length=3)
    dice_payout = discord.ui.TextInput(label="Pagamento /dice", max_length=3)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.casino_min_bet.default = str(config["casino_min_bet"])
        self.casino_max_bet.default = str(config["casino_max_bet"])
        self.casino_cooldown.default = str(config["casino_cooldown"])
        self.coinflip_payout.default = str(config["coinflip_payout"])
        self.dice_payout.default = str(config["dice_payout"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "casino_min_bet": int(self.casino_min_bet.value),
                "casino_max_bet": int(self.casino_max_bet.value),
                "casino_cooldown": int(self.casino_cooldown.value),
                "coinflip_payout": int(self.coinflip_payout.value),
                "dice_payout": int(self.dice_payout.value),
            }
            if not (
                1 <= values["casino_min_bet"] <= values["casino_max_bet"] <= MAX_BALANCE
                and 0 <= values["casino_cooldown"] <= 86400
                and 2 <= values["coinflip_payout"] <= 100
                and 2 <= values["dice_payout"] <= 100
            ):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Use aposta mínima ≥1, máxima ≥mínima, cooldown 0-86400s e pagamentos 2-100.",
                ephemeral=True,
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Cassino configurado.", ephemeral=True)


class SlotsModal(discord.ui.Modal, title="Configurar /slots"):
    slots_triple_payout = discord.ui.TextInput(label="Pagamento 3 iguais", max_length=3)
    slots_pair_payout = discord.ui.TextInput(label="Pagamento 2 iguais", max_length=3)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.slots_triple_payout.default = str(config["slots_triple_payout"])
        self.slots_pair_payout.default = str(config["slots_pair_payout"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            triple = int(self.slots_triple_payout.value)
            pair = int(self.slots_pair_payout.value)
            if not (2 <= pair < triple <= 100):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Use pagamentos de 2 a 100, com 3 iguais maior que 2 iguais.", ephemeral=True
            )
            return
        self.cog.config(self.guild_id).update(
            {"slots_triple_payout": triple, "slots_pair_payout": pair}
        )
        self.cog.save()
        await interaction.response.send_message("Pagamentos de /slots salvos.", ephemeral=True)


class EconomyDashboard(discord.ui.View):
    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        add_language_button(self, guild_id)

    async def manager(self, interaction: discord.Interaction) -> bool:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem configurar a economia.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Mínimos", style=discord.ButtonStyle.primary, row=0)
    async def core(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(CoreModal(self.cog, self.guild_id))

    @discord.ui.button(label="Diária", style=discord.ButtonStyle.primary, row=0)
    async def rewards(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(RewardsModal(self.cog, self.guild_id))

    @discord.ui.button(label="Cooldowns", style=discord.ButtonStyle.secondary, row=0)
    async def cooldowns(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(CooldownModal(self.cog, self.guild_id))

    @discord.ui.button(label="Minérios", style=discord.ButtonStyle.secondary, row=1)
    async def ores(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(OreRatesModal(self.cog, self.guild_id))

    @discord.ui.button(label="Peixes", style=discord.ButtonStyle.secondary, row=1)
    async def fish(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(FishRatesModal(self.cog, self.guild_id))

    @discord.ui.button(label="Adicionar", style=discord.ButtonStyle.success, row=1)
    async def add_product(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(ProductModal(self.cog, self.guild_id))

    @discord.ui.button(label="Remover", style=discord.ButtonStyle.danger, row=2)
    async def remove_product(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(RemoveProductModal(self.cog, self.guild_id))

    @discord.ui.button(label="Moeda", style=discord.ButtonStyle.primary, row=3)
    async def coin(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(CoinModal(self.cog, self.guild_id))

    @discord.ui.button(label="Cassino", style=discord.ButtonStyle.primary, row=3)
    async def casino(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(CasinoModal(self.cog, self.guild_id))

    @discord.ui.button(label="Slots", style=discord.ButtonStyle.secondary, row=3)
    async def slots(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.manager(interaction):
            await interaction.response.send_modal(SlotsModal(self.cog, self.guild_id))

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=2)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(self.guild_id),
            view=EconomyDashboard(self.cog, self.guild_id),
        )


class ShopView(discord.ui.View):
    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        for product in cog.config(guild_id)["shop"][:12]:
            button = discord.ui.Button(
                label=f"{product['name']} — {product['price']}",
                style=discord.ButtonStyle.primary,
                custom_id=f"eco_buy:{product['id']}",
            )
            button.callback = self.make_callback(int(product["id"]))
            self.add_item(button)

    def make_callback(self, product_id: int):
        async def callback(interaction: discord.Interaction) -> None:
            result = await self.cog.buy(interaction.guild, interaction.user, product_id)
            if interaction.response.is_done():
                await interaction.followup.send(result, ephemeral=True)
            else:
                await interaction.response.send_message(result, ephemeral=True)

        return callback


class EconomyCog(commands.Cog):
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
        for key in ("ore_rates", "fish_rates"):
            defaults = DEFAULT_CONFIG[key]
            current = config.get(key)
            if not isinstance(current, dict) or set(current) != set(defaults):
                config[key] = deepcopy(defaults)
        if not isinstance(config.get("shop"), list):
            config["shop"] = []
        for key in (
            "casino_min_bet", "casino_max_bet", "casino_cooldown",
            "coinflip_payout", "dice_payout", "slots_triple_payout", "slots_pair_payout",
            "loan_max", "loan_cooldown", "debt_cap",
        ):
            try:
                config[key] = int(config[key])
            except (TypeError, ValueError):
                config[key] = int(DEFAULT_CONFIG[key])
        if not str(config.get("coin_name") or "").strip():
            config["coin_name"] = DEFAULT_CONFIG["coin_name"]
        if not str(config.get("coin_emoji") or "").strip():
            config["coin_emoji"] = DEFAULT_CONFIG["coin_emoji"]
        return config

    def account(self, guild_id: int, user_id: int) -> dict:
        accounts = self.data.setdefault("accounts", {}).setdefault(str(guild_id), {})
        account = accounts.setdefault(str(user_id), new_account())
        for key, value in new_account().items():
            account.setdefault(key, deepcopy(value))
        for key in ("ores", "fish", "inventory"):
            if not isinstance(account.get(key), dict):
                account[key] = {}
            for name, amount in new_account()[key].items():
                account[key].setdefault(name, deepcopy(amount))
        for key in ("casino_at", "casino_bets", "casino_wins", "casino_losses", "casino_profit", "debt", "loan_at"):
            try:
                account[key] = int(account[key])
            except (TypeError, ValueError):
                account[key] = int(new_account()[key])
        return account

    def next_product_id(self, products: list[dict]) -> int:
        used = {int(product.get("id", 0)) for product in products}
        return next(index for index in range(1, 13) if index not in used)

    def add_coins(self, account: dict, amount: int) -> int:
        before = int(account.get("coins", 0))
        granted = min(max(0, amount), MAX_BALANCE - before)
        account["coins"] = before + granted
        account["lifetime_coins"] = int(account.get("lifetime_coins", 0)) + granted
        self.mark_dirty()
        return granted

    def cooldown_remaining(self, account: dict, field: str, seconds: int) -> int:
        import time

        return max(0, int(account.get(field, 0)) + int(seconds) - int(time.time()))

    def mark_now(self, account: dict, field: str) -> None:
        import time

        account[field] = int(time.time())

    async def award_gamification_xp(self, interaction: discord.Interaction, amount: int) -> None:
        cog = self.bot.get_cog("GamificationCog")
        if cog is None or interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return
        account = cog.account(interaction.guild.id, interaction.user.id)
        account["daily_date"] = utc_date()
        account["stats"]["dailies"] = int(account["stats"].get("dailies", 0)) + 1
        cog.bump(account, "dailies")
        await cog.award_xp(account, interaction.guild, interaction.user, amount)
        cog.save()

    def dashboard_embed(self, guild_id: int) -> discord.Embed:
        config = self.config(guild_id)
        embed = discord.Embed(title="Painel da economia King XF", color=discord.Color.gold())
        embed.description = "Configure todos os valores mínimos, chances, moeda, cassino e produtos da loja."
        embed.add_field(
            name="Moeda",
            value=f"{config['coin_emoji']} `{config['coin_name']}`",
            inline=True,
        )
        embed.add_field(
            name="Cassino",
            value=(
                f"Aposta: {coin_label(config, int(config['casino_min_bet']))} a "
                f"{coin_label(config, int(config['casino_max_bet']))}\n"
                f"Cooldown: {int(config['casino_cooldown'])}s · "
                f"coinflip ×{int(config['coinflip_payout'])} · dados ×{int(config['dice_payout'])}\n"
                f"slots: 3 iguais ×{int(config['slots_triple_payout'])} · "
                f"2 iguais ×{int(config['slots_pair_payout'])}"
            ),
            inline=False,
        )
        embed.add_field(
            name="Ganhos",
            value=(
                f"/work: {config['work_min']}–{config['work_max']}\n"
                f"/mine: {config['mine_min']}–{config['mine_max']}\n"
                f"/fish: {config['fish_min']}–{config['fish_max']}\n"
                f"/daily: {config['daily_min']} + {config['daily_streak_bonus']} por sequência "
                f"(máx. {config['daily_streak_cap']})"
            ),
            inline=False,
        )
        embed.add_field(
            name="Cooldowns",
            value=(
                f"work {config['work_cooldown']}s · mine {config['mine_cooldown']}s · "
                f"fish {config['fish_cooldown']}s"
            ),
            inline=False,
        )
        embed.add_field(name="Minérios", value=format_rate_map(config["ore_rates"], ORE_LABELS), inline=False)
        embed.add_field(name="Peixes", value=format_rate_map(config["fish_rates"], FISH_LABELS), inline=False)
        products = config["shop"]
        product_lines = [
            f"`{product['id']}` {product['name']} — {coin_label(config, int(product['price']))}"
            for product in products
        ]
        embed.add_field(
            name="Loja",
            value="\n".join(product_lines) if product_lines else "Nenhum produto cadastrado.",
            inline=False,
        )
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def wallet_embed(self, guild_id: int, user: discord.abc.User) -> discord.Embed:
        account = self.account(guild_id, user.id)
        config = self.config(guild_id)
        coins = int(account["coins"])
        debt = int(account.get("debt", 0))
        net = coins - debt
        color = discord.Color.red() if net < 0 else discord.Color.gold()
        embed = discord.Embed(title=f"Carteira de {user.display_name}", color=color)
        embed.set_thumbnail(url=user.display_avatar.url)
        embed.add_field(name="Saldo", value=coin_label(config, coins), inline=True)
        embed.add_field(name="Total ganho", value=coin_label(config, int(account['lifetime_coins'])), inline=True)
        embed.add_field(name="Sequência", value=f"{int(account['streak'])} dia(s)", inline=True)
        embed.add_field(name="Dívida com o banco", value=coin_label(config, debt), inline=True)
        embed.add_field(name="Saldo líquido", value=coin_label(config, net), inline=True)
        if net < 0:
            embed.set_footer(text="Saldo negativo: pague o empréstimo para voltar ao positivo.")
        return embed

    @app_commands.command(name="ecodashboard", description="Configure a economia, os ganhos e a loja.")
    async def ecodashboard(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_server_manager(interaction):
            await interaction.response.send_message("Você precisa de Gerenciar Servidor para abrir este painel.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild.id),
            view=EconomyDashboard(self, interaction.guild.id),
            ephemeral=True,
        )

    @app_commands.command(name="work", description="Trabalhe e ganhe moedas do servidor.")
    async def work(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        remaining = self.cooldown_remaining(account, "work_at", config["work_cooldown"])
        if remaining:
            await interaction.response.send_message(f"Volte em {remaining}s para trabalhar de novo.", ephemeral=True)
            return
        reward = random.randint(int(config["work_min"]), int(config["work_max"]))
        granted = self.add_coins(account, reward)
        self.mark_now(account, "work_at")
        self.save()
        await interaction.response.send_message(
            f"Você trabalhou e ganhou **{coin_label(config, granted)}**."
        )

    @app_commands.command(name="mine", description="Mine minérios e venda por moedas.")
    async def mine(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        remaining = self.cooldown_remaining(account, "mine_at", config["mine_cooldown"])
        if remaining:
            await interaction.response.send_message(f"Volte em {remaining}s para minerar de novo.", ephemeral=True)
            return
        ore = weighted_pick(config["ore_rates"])
        base = random.randint(int(config["mine_min"]), int(config["mine_max"]))
        reward = min(MAX_BALANCE, base * ORE_MULTIPLIERS[ore])
        granted = self.add_coins(account, reward)
        account["ores"][ore] = int(account["ores"].get(ore, 0)) + 1
        self.mark_now(account, "mine_at")
        self.save()
        await interaction.response.send_message(
            f"Você encontrou **{ORE_LABELS[ore]}** e vendeu por **{coin_label(config, granted)}**."
        )

    @app_commands.command(name="fish", description="Pesque peixes e venda por moedas.")
    async def fish(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        remaining = self.cooldown_remaining(account, "fish_at", config["fish_cooldown"])
        if remaining:
            await interaction.response.send_message(f"Volte em {remaining}s para pescar de novo.", ephemeral=True)
            return
        fish = weighted_pick(config["fish_rates"])
        base = random.randint(int(config["fish_min"]), int(config["fish_max"]))
        reward = min(MAX_BALANCE, base * FISH_MULTIPLIERS[fish])
        granted = self.add_coins(account, reward)
        account["fish"][fish] = int(account["fish"].get(fish, 0)) + 1
        self.mark_now(account, "fish_at")
        self.save()
        await interaction.response.send_message(
            f"Você pescou **{FISH_LABELS[fish]}** e vendeu por **{coin_label(config, granted)}**."
        )

    @app_commands.command(name="daily", description="Pegue moedas diárias e aumente sua sequência.")
    async def daily(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        today = utc_date()
        if account["daily_date"] == today:
            await interaction.response.send_message("Você já pegou a diária de hoje.", ephemeral=True)
            return
        last = str(account.get("daily_date", ""))
        streak = int(account.get("streak", 0))
        if last:
            difference = datetime.now(timezone.utc).toordinal() - utc_ordinal(last)
            streak = streak + 1 if difference == 1 else 1
        else:
            streak = 1
        bonus_steps = min(streak - 1, int(config["daily_streak_cap"]))
        reward = int(config["daily_min"]) + bonus_steps * int(config["daily_streak_bonus"])
        account["daily_date"] = today
        account["streak"] = streak
        granted = self.add_coins(account, reward)
        self.save()
        gamification = self.bot.get_cog("GamificationCog")
        xp_amount = int(gamification.config(interaction.guild.id)["daily_xp"]) if gamification else 0
        if xp_amount:
            await self.award_gamification_xp(interaction, xp_amount)
        await interaction.response.send_message(
            f"Diária coletada: **{coin_label(config, granted)}**. Sequência: **{streak} dia(s)**."
        )

    def validate_bet(
        self,
        config: dict[str, Any],
        account: dict[str, Any],
        bet: int,
    ) -> str | None:
        minimum = int(config["casino_min_bet"])
        maximum = int(config["casino_max_bet"])
        if bet < minimum or bet > maximum:
            return f"Aposta entre {coin_label(config, minimum, short=True)} e {coin_label(config, maximum, short=True)}."
        if int(account["coins"]) < bet:
            return f"Saldo insuficiente: {coin_label(config, int(account['coins']))}."
        remaining = self.cooldown_remaining(account, "casino_at", int(config["casino_cooldown"]))
        if remaining:
            return f"Espere {remaining}s para apostar de novo."
        return None

    def start_bet(self, config: dict[str, Any], account: dict[str, Any], bet: int) -> None:
        account["coins"] = int(account["coins"]) - bet
        account["casino_bets"] = int(account.get("casino_bets", 0)) + 1
        self.mark_now(account, "casino_at")
        self.mark_dirty()

    def settle_bet(
        self,
        config: dict[str, Any],
        account: dict[str, Any],
        bet: int,
        payout: int,
        won: bool,
    ) -> int:
        if won:
            granted = self.add_coins(account, payout)
            account["casino_wins"] = int(account.get("casino_wins", 0)) + 1
            account["casino_profit"] = int(account.get("casino_profit", 0)) + granted - bet
            return granted
        account["casino_losses"] = int(account.get("casino_losses", 0)) + 1
        account["casino_profit"] = int(account.get("casino_profit", 0)) - bet
        self.mark_dirty()
        return 0

    @app_commands.command(name="coinflip", description="Aposte em cara ou coroa.")
    @app_commands.describe(bet="Valor da aposta", choice="Cara ou coroa")
    @app_commands.choices(choice=[
        app_commands.Choice(name="Cara", value="cara"),
        app_commands.Choice(name="Coroa", value="coroa"),
    ])
    async def coinflip(
        self,
        interaction: discord.Interaction,
        bet: app_commands.Range[int, 1, MAX_BALANCE],
        choice: str,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        error = self.validate_bet(config, account, bet)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        self.start_bet(config, account, bet)
        result = random.choice(("cara", "coroa"))
        won = result == choice
        payout = min(MAX_BALANCE, bet * int(config["coinflip_payout"])) if won else 0
        granted = self.settle_bet(config, account, bet, payout, won)
        self.save()
        label = "Cara" if result == "cara" else "Coroa"
        if won:
            await interaction.response.send_message(
                f"{config['coin_emoji']} Deu **{label}**. Você ganhou **{coin_label(config, granted)}**."
            )
        else:
            await interaction.response.send_message(
                f"{config['coin_emoji']} Deu **{label}**. Você perdeu {coin_label(config, bet)}."
            )

    @app_commands.command(name="dice", description="Aposte em um número de 1 a 6.")
    @app_commands.describe(bet="Valor da aposta", guess="Número escolhido")
    async def dice(
        self,
        interaction: discord.Interaction,
        bet: app_commands.Range[int, 1, MAX_BALANCE],
        guess: app_commands.Range[int, 1, 6],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        error = self.validate_bet(config, account, bet)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        self.start_bet(config, account, bet)
        result = random.randint(1, 6)
        won = result == guess
        payout = min(MAX_BALANCE, bet * int(config["dice_payout"])) if won else 0
        granted = self.settle_bet(config, account, bet, payout, won)
        self.save()
        if won:
            await interaction.response.send_message(
                f"🎲 Deu **{result}**. Você acertou e ganhou **{coin_label(config, granted)}**."
            )
        else:
            await interaction.response.send_message(
                f"🎲 Deu **{result}**. Você perdeu {coin_label(config, bet)}."
            )

    @app_commands.command(name="slots", description="Gire as máquinas de slots com moedas.")
    @app_commands.describe(bet="Valor da aposta")
    async def slots(
        self,
        interaction: discord.Interaction,
        bet: app_commands.Range[int, 1, MAX_BALANCE],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        error = self.validate_bet(config, account, bet)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        self.start_bet(config, account, bet)
        reels = random.choices(SLOT_SYMBOLS, weights=SLOT_WEIGHTS, k=3)
        unique = len(set(reels))
        multiplier = 0
        if unique == 1:
            multiplier = int(config["slots_triple_payout"])
        elif unique == 2:
            multiplier = int(config["slots_pair_payout"])
        won = multiplier > 0
        payout = min(MAX_BALANCE, bet * multiplier) if won else 0
        granted = self.settle_bet(config, account, bet, payout, won)
        self.save()
        board = " | ".join(reels)
        if won:
            await interaction.response.send_message(
                f"{board}\nVocê ganhou **{coin_label(config, granted)}**."
            )
        else:
            await interaction.response.send_message(
                f"{board}\nSem combinação. Você perdeu {coin_label(config, bet)}."
            )

    @app_commands.command(name="casino", description="Veja seus números e o lucro do cassino.")
    async def casino(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        embed = discord.Embed(title="Seu cassino", color=discord.Color.purple())
        embed.description = (
            f"Aposta mínima: {coin_label(config, int(config['casino_min_bet']))}\n"
            f"Aposta máxima: {coin_label(config, int(config['casino_max_bet']))}\n"
            f"/coinflip ×{int(config['coinflip_payout'])} · /dice ×{int(config['dice_payout'])} · "
            f"/slots 3 iguais ×{int(config['slots_triple_payout'])}"
        )
        embed.add_field(name="Apostas", value=str(int(account['casino_bets'])), inline=True)
        embed.add_field(name="Vitórias", value=str(int(account['casino_wins'])), inline=True)
        embed.add_field(name="Derrotas", value=str(int(account['casino_losses'])), inline=True)
        embed.add_field(
            name="Lucro",
            value=str(int(account['casino_profit'])),
            inline=True,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="wallet", description="Veja seu saldo ou o de outro membro.")
    @app_commands.describe(member="Membro opcional")
    async def wallet(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        target = member or interaction.user
        await interaction.response.send_message(
            embed=self.wallet_embed(interaction.guild.id, target),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="ecoranking", description="Veja o ranking de moedas do servidor.")
    async def ecoranking(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        accounts = self.data.get("accounts", {}).get(str(interaction.guild.id), {})
        ranking = sorted(
            accounts.items(),
            key=lambda pair: int(pair[1].get("coins", 0)) - int(pair[1].get("debt", 0)),
            reverse=True,
        )[:10]
        config = self.config(interaction.guild.id)
        lines = [
            f"**{index}.** <@{user_id}> — "
            f"{coin_label(config, int(data.get('coins', 0)) - int(data.get('debt', 0)))}"
            for index, (user_id, data) in enumerate(ranking, 1)
        ]
        embed = discord.Embed(title=f"Ranking de {config['coin_name']}", color=discord.Color.gold())
        embed.description = "\n".join(lines) if lines else "Nenhuma moeda registrada ainda."
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="inventory", description="Veja seus minérios, peixes e itens comprados.")
    async def inventory(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        account = self.account(interaction.guild.id, interaction.user.id)
        embed = discord.Embed(title="Seu inventário", color=discord.Color.blurple())
        embed.add_field(
            name="Minérios",
            value="\n".join(f"{ORE_LABELS[name]}: {int(account['ores'].get(name, 0))}" for name in ORE_NAMES),
            inline=True,
        )
        embed.add_field(
            name="Peixes",
            value="\n".join(f"{FISH_LABELS[name]}: {int(account['fish'].get(name, 0))}" for name in FISH_NAMES),
            inline=True,
        )
        bought = account.get("inventory", {})
        embed.add_field(
            name="Itens comprados",
            value="\n".join(f"{name} ×{amount}" for name, amount in bought.items()) or "Nenhum",
            inline=False,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="shop", description="Abra a loja de moedas do servidor.")
    async def shop(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        embed = discord.Embed(title="Loja do servidor", color=discord.Color.green())
        embed.description = "Clique em um produto para comprar. O ID também funciona em `/buy`."
        for product in config["shop"]:
            extra = (
                f"Cargo <@&{product['role_id']}>" if product["kind"] == "cargo" else product["kind"]
            )
            embed.add_field(
                name=f"`{product['id']}` {product['name']} — {coin_label(config, int(product['price']))}",
                value=f"{product['description'] or 'Sem descrição'} · {extra}",
                inline=False,
            )
        if not config["shop"]:
            embed.description = "Nenhum produto cadastrado. Um gerente pode cadastrar pelo `/ecodashboard`."
        await interaction.response.send_message(
            embed=embed,
            view=ShopView(self, interaction.guild.id),
            ephemeral=True,
        )

    @app_commands.command(name="buy", description="Compre um produto da loja pelo ID.")
    @app_commands.describe(product_id="ID do produto mostrado no /shop")
    async def buy_command(self, interaction: discord.Interaction, product_id: int) -> None:
        result = await self.buy(interaction.guild, interaction.user, product_id)
        await interaction.response.send_message(result, ephemeral=True)

    async def buy(
        self,
        guild: discord.Guild | None,
        user: discord.abc.User,
        product_id: int,
    ) -> str:
        if guild is None:
            return "Use a loja dentro de um servidor."
        config = self.config(guild.id)
        product = next((item for item in config["shop"] if int(item["id"]) == product_id), None)
        if product is None:
            return "Produto não encontrado."
        account = self.account(guild.id, user.id)
        price = int(product["price"])
        if price <= 0:
            return "Produto inválido."
        if int(account["coins"]) < price:
            return f"Você não tem {config['coin_name']} suficientes."
        role = None
        member = None
        if product["kind"] == "cargo":
            role = guild.get_role(int(product["role_id"]))
            member = guild.get_member(user.id)
            if role is None or member is None:
                return "Cargo indisponível no momento; nada foi cobrado."
            if guild.me is None or role >= guild.me.top_role or not guild.me.guild_permissions.manage_roles:
                return "Não tenho permissão para entregar esse cargo. Procure a equipe."
        account["coins"] = int(account["coins"]) - price
        if product["kind"] == "cargo":
            try:
                await member.add_roles(role, reason="King XF shop purchase")
            except (discord.Forbidden, discord.HTTPException):
                account["coins"] = int(account["coins"]) + price
                return "Não consegui entregar o cargo; nada foi cobrado."
        else:
            name = str(product["name"])
            bought = account.setdefault("inventory", {})
            bought[name] = int(bought.get(name, 0)) + 1
        self.save()
        return f"Compra concluída: **{product['name']}**."

    @app_commands.command(name="pagar", description="Transfira moedas para outro membro.")
    @app_commands.describe(member="Quem vai receber", amount="Quantidade de moedas")
    async def pay(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 1, MAX_BALANCE],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        if member.id == interaction.user.id:
            await interaction.response.send_message("Você não pode transferir para si mesmo.", ephemeral=True)
            return
        if member.bot:
            await interaction.response.send_message("Bots não recebem moedas.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        sender = self.account(interaction.guild.id, interaction.user.id)
        receiver = self.account(interaction.guild.id, member.id)
        if int(sender["coins"]) < amount:
            await interaction.response.send_message(
                f"Saldo insuficiente. Você tem {coin_label(config, int(sender['coins']))}.",
                ephemeral=True,
            )
            return
        room = MAX_BALANCE - int(receiver["coins"])
        if room <= 0:
            await interaction.response.send_message(
                "O saldo de quem vai receber já está no máximo.", ephemeral=True
            )
            return
        actual = min(amount, room)
        sender["coins"] = int(sender["coins"]) - actual
        granted = self.add_coins(receiver, actual)
        self.mark_dirty()
        self.save()
        note = "" if actual == amount else f" (o restante não entrou: limite de saldo do destinatário)"
        await interaction.response.send_message(
            f"Você transferiu **{coin_label(config, granted)}** para {member.mention}{note}.\n"
            f"Seu saldo agora: {coin_label(config, int(sender['coins']))}.",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="emprestimo", description="Pegue um empréstimo de moedas do banco.")
    @app_commands.describe(amount="Quanto deseja pegar emprestado")
    async def loan(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, MAX_BALANCE],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        max_loan = int(config["loan_max"])
        debt_cap = int(config["debt_cap"])
        debt = int(account.get("debt", 0))
        if amount > max_loan:
            await interaction.response.send_message(
                f"O máximo por empréstimo é {coin_label(config, max_loan)}.", ephemeral=True
            )
            return
        if debt + amount > debt_cap:
            await interaction.response.send_message(
                f"Limite de dívida atingido ({coin_label(config, debt_cap)}). "
                f"Sua dívida atual: {coin_label(config, debt)}.",
                ephemeral=True,
            )
            return
        if int(account["coins"]) + amount > MAX_BALANCE:
            await interaction.response.send_message(
                "Seu saldo chegaria ao máximo; peça um valor menor.", ephemeral=True
            )
            return
        cooldown = int(config["loan_cooldown"])
        if cooldown:
            remaining = self.cooldown_remaining(account, "loan_at", cooldown)
            if remaining:
                await interaction.response.send_message(
                    f"Espere {remaining}s para pegar outro empréstimo.", ephemeral=True
                )
                return
        granted = self.add_coins(account, amount)
        account["debt"] = debt + amount
        self.mark_now(account, "loan_at")
        self.save()
        await interaction.response.send_message(
            f"🏦 O banco emprestou **{coin_label(config, granted)}**.\n"
            f"Saldo: {coin_label(config, int(account['coins']))} · "
            f"Dívida: {coin_label(config, int(account['debt']))}.\n"
            f"Use `/pagaremprestimo` para pagar."
        )

    @app_commands.command(name="pagaremprestimo", description="Pague a dívida do empréstimo ao banco.")
    @app_commands.describe(amount="Quanto pagar (vazio = pagar tudo o que der)")
    async def repay(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, MAX_BALANCE] | None = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        debt = int(account.get("debt", 0))
        if debt <= 0:
            await interaction.response.send_message("Você não tem dívida com o banco.", ephemeral=True)
            return
        wanted = debt if amount is None else min(amount, debt)
        pay_amount = min(wanted, int(account["coins"]))
        if pay_amount <= 0:
            await interaction.response.send_message(
                f"Você não tem moedas para pagar. Dívida atual: {coin_label(config, debt)}.",
                ephemeral=True,
            )
            return
        account["coins"] = int(account["coins"]) - pay_amount
        account["debt"] = debt - pay_amount
        self.mark_dirty()
        self.save()
        remaining = int(account["debt"])
        if remaining <= 0:
            await interaction.response.send_message(
                f"✅ Empréstimo quitado! Você pagou {coin_label(config, pay_amount)}."
            )
        else:
            await interaction.response.send_message(
                f"Você pagou {coin_label(config, pay_amount)}. "
                f"Dívida restante: {coin_label(config, remaining)} · "
                f"Saldo: {coin_label(config, int(account['coins']))}."
            )

    @app_commands.command(name="banco", description="Veja as regras do banco e sua dívida.")
    async def bank(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        coins = int(account["coins"])
        debt = int(account.get("debt", 0))
        net = coins - debt
        embed = discord.Embed(
            title="🏦 Banco King XF",
            color=discord.Color.red() if net < 0 else discord.Color.blurple(),
        )
        embed.add_field(name="Empréstimo máximo", value=coin_label(config, int(config["loan_max"])), inline=True)
        embed.add_field(name="Limite de dívida", value=coin_label(config, int(config["debt_cap"])), inline=True)
        embed.add_field(name="Cooldown", value=f"{int(config['loan_cooldown'])}s", inline=True)
        embed.add_field(name="Seu saldo", value=coin_label(config, coins), inline=True)
        embed.add_field(name="Sua dívida", value=coin_label(config, debt), inline=True)
        embed.add_field(name="Saldo líquido", value=coin_label(config, net), inline=True)
        embed.description = (
            "`/emprestimo` — pegue moedas emprestadas\n"
            "`/pagaremprestimo` — pague a dívida\n"
            "`/pagar` — transfira moedas para outro membro"
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EconomyCog(bot))
